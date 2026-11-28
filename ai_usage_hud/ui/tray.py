"""System tray icon — port of the NSStatusItem in App.swift.

Tooltip/icon shows ``Φ <maxUsed>%`` across visible snapshots; left-click
toggles the HUD; right-click opens the shared context menu.
"""
from __future__ import annotations

import logging
import sys
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from .widgets import T

logger = logging.getLogger("ai_usage_hud.ui.tray")

_ICON_SIZE = 22


def phi_icon(percent: Optional[float]) -> QPixmap:
    """Generate the Φ tray glyph with the max-used percentage."""
    pm = QPixmap(_ICON_SIZE, _ICON_SIZE)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    f = QFont("Segoe UI")
    f.setPixelSize(11)
    f.setBold(True)
    p.setFont(f)
    if percent is None:
        p.setPen(QColor("#8E8E93"))
        p.drawText(pm.rect(), Qt.AlignCenter, "Φ")
    else:
        p.setPen(QColor("#FFFFFF"))
        p.drawText(pm.rect(), Qt.AlignCenter, "Φ")
        # small % under the phi is unreadable at 22px; bake into tooltip instead
    p.end()
    return pm


class TrayIcon(QSystemTrayIcon):
    def __init__(self, store, hud, menu_builder, parent=None):
        super().__init__(parent)
        self.store = store
        self.hud = hud
        self._menu_builder = menu_builder
        self.setIcon(phi_icon(None))
        self.setToolTip("Φ")
        self._menu: Optional[QMenu] = None
        self.activated.connect(self._on_activated)
        # poll snapshots cheaply (store may not support subscribe on all builds)
        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    def _on_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:  # left click
            self.hud.toggle_visible()
        elif reason == QSystemTrayIcon.Context:
            self._show_menu()

    def _show_menu(self):
        self._menu = self._menu_builder()
        self._menu.popup(QCursor_pos())

    def refresh(self):
        try:
            snaps = self._visible_snapshots()
        except Exception:
            snaps = []
        hot = None
        for s in snaps:
            try:
                mu = s.max_used
            except Exception:
                continue
            if hot is None or mu > hot:
                hot = mu
        if hot is None:
            self.setIcon(phi_icon(None))
            self.setToolTip("Φ")
        else:
            self.setIcon(phi_icon(hot))
            self.setToolTip(f"Φ {round(hot)}%")

    def _visible_snapshots(self):
        fn = getattr(self.store, "visible", None)
        if callable(fn):
            return fn()
        return getattr(self.store, "snapshots", []) or []


def QCursor_pos():
    from PySide6.QtGui import QCursor
    return QCursor.pos()
