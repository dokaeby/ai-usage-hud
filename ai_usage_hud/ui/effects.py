"""HUD visual effects — port of the Effects/MatrixRain/Glow pieces of Views.swift.

- ScanlinesOverlay: 1px black line every 3px.
- VignetteOverlay: radial gradient darkening the corners.
- MatrixRain: katakana + digits falling columns at ~12fps.
- apply_glow: approximates the SwiftUI shadow with QGraphicsDropShadowEffect.
"""
from __future__ import annotations

import math
import time
from typing import Optional

from PySide6.QtCore import QLineF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QWidget

from .theme import Theme


class ScanlinesOverlay(QWidget):
    """1px black line every 3px, non-interactive."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _e):
        p = QPainter(self)
        pen = QPen(QColor(0, 0, 0, 71))  # black @ ~0.28
        pen.setWidthF(1)
        p.setPen(pen)
        y = 0.5
        while y < self.height():
            p.drawLine(QLineF(0, y, self.width(), y))
            y += 3
        p.end()


class VignetteOverlay(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _e):
        from PySide6.QtGui import QBrush
        p = QPainter(self)
        w, h = self.width(), self.height()
        r = max(w, h)
        # clear until ~0.3r then fade to 0.4 black at the edge (Swift RadialGradient)
        grad = QRadialGradient(w / 2, h / 2, r * 0.75)
        grad.setColorAt(0.0, QColor(0, 0, 0, 0))
        grad.setColorAt(0.4, QColor(0, 0, 0, 0))
        grad.setColorAt(1.0, QColor(0, 0, 0, 102))
        p.fillRect(self.rect(), QBrush(grad))
        p.end()


class MatrixRain(QWidget):
    """Falling katakana/digit columns behind the text (theme.effects.rain)."""

    GLYPHS = "ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾁﾂﾃﾄﾅﾆﾇﾈﾉ0123456789:=*+<>"

    def __init__(self, color: QColor, parent=None):
        super().__init__(parent)
        self.color = color
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._timer = QTimer(self)
        self._timer.setInterval(int(1000 / 12))
        self._timer.timeout.connect(self.update)
        self._timer.start()

    def paintEvent(self, _e):
        p = QPainter(self)
        t = time.monotonic()
        cell = 11.0
        cols = int(self.width() / cell) + 1
        rows = int(self.height() / cell) + 1
        glyphs = self.GLYPHS
        font = QFont("Consolas")
        font.setPixelSize(10)
        p.setFont(font)
        base = QColor(self.color)
        for c in range(cols):
            seed = (c * 40503 + 7919) & 0xFFFF
            speed = 3.0 + (seed % 7)
            span = rows + 14
            head = int((t * speed + (seed % 97)) % span)
            for k in range(12):
                r = head - k
                if r < 0 or r >= rows:
                    continue
                gi = (seed + r * 31 + int(t * 3)) % len(glyphs)
                alpha = 0.95 if k == 0 else 0.6 * (1 - k / 12)
                col = QColor(base)
                col.setAlphaF(alpha * 0.28)  # whole layer sits at ~0.28 opacity
                p.setPen(col)
                p.drawText(QRectF(c * cell, r * cell, cell, cell),
                           Qt.AlignCenter, glyphs[gi])
        p.end()


def apply_glow(widget: QWidget, theme: Theme) -> None:
    """Approximate the SwiftUI `.shadow` glow with a drop-shadow effect."""
    if not theme.effects.get("glow"):
        return
    fx = QGraphicsDropShadowEffect(widget)
    c = theme.qcolor("fg")
    c.setAlphaF(0.55)
    fx.setColor(c)
    fx.setBlurRadius(float(theme.effects.get("glowRadius", 3)) * 4)
    fx.setOffset(0, 0)
    widget.setGraphicsEffect(fx)


def effects_overlay(theme: Theme, parent: QWidget) -> QWidget:
    """Scanlines + vignette stacked over the panel (non-interactive)."""
    host = QWidget(parent)
    host.setAttribute(Qt.WA_TransparentForMouseEvents, True)
    host.setStyleSheet("background:transparent;")
    return host
