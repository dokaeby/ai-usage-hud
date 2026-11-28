"""HUD window — Python port of WindowChrome.swift (HUDPanel).

Frameless, translucent, topmost QWidget. Drag by background, 8-edge resize
(9px grip, min 240x140), screen-edge snap on drag end, click-through mode with
Alt-key polling (GetAsyncKeyState VK_MENU) so the HUD stays grabbable while
Alt is held — the Windows analogue of macOS ⌥.
"""
from __future__ import annotations

import logging
import sys
from typing import Optional

from PySide6.QtCore import QSettings, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QMouseEvent
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ..prefs import Prefs
from .effects import MatrixRain, ScanlinesOverlay, VignetteOverlay
from .theme import Theme, load_theme
from .views import HudView, panel_stylesheet

logger = logging.getLogger("ai_usage_hud.ui.hud_window")

MIN_WIDTH = 240
MIN_HEIGHT = 140
GRIP = 9
SNAP_THRESHOLD = 14
SNAP_GAP = 4

if sys.platform == "win32":
    import ctypes
    _user32 = ctypes.windll.user32
    VK_MENU = 0x12

    def _alt_held() -> bool:
        return bool(_user32.GetAsyncKeyState(VK_MENU) & 0x8000)
else:
    def _alt_held() -> bool:
        # macOS dev fallback: no reliable equivalent without permissions
        return False


class _FxHost(QWidget):
    """Container that stretches every effect overlay over the full panel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background:transparent;")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        for child in self.findChildren(QWidget):
            if child is not self:
                child.setGeometry(self.rect())


class _ResizeEdge:
    N, S, E, W, NE, NW, SE, SW = range(8)

    @staticmethod
    def at(p: QPoint, size, grip: int = GRIP) -> Optional[int]:
        x, y = p.x(), p.y()
        if x < -2 or y < -2 or x > size.width() + 2 or y > size.height() + 2:
            return None
        left = x <= grip
        right = x >= size.width() - grip
        top = y <= grip
        bottom = y >= size.height() - grip
        if top and left:
            return _ResizeEdge.NW
        if top and right:
            return _ResizeEdge.NE
        if bottom and left:
            return _ResizeEdge.SW
        if bottom and right:
            return _ResizeEdge.SE
        if top:
            return _ResizeEdge.N
        if bottom:
            return _ResizeEdge.S
        if left:
            return _ResizeEdge.W
        if right:
            return _ResizeEdge.E
        return None

    @staticmethod
    def cursor(edge: int) -> Qt.CursorShape:
        return {
            _ResizeEdge.N: Qt.SizeVerCursor, _ResizeEdge.S: Qt.SizeVerCursor,
            _ResizeEdge.E: Qt.SizeHorCursor, _ResizeEdge.W: Qt.SizeHorCursor,
            _ResizeEdge.NE: Qt.SizeBDiagCursor, _ResizeEdge.SW: Qt.SizeBDiagCursor,
            _ResizeEdge.NW: Qt.SizeFDiagCursor, _ResizeEdge.SE: Qt.SizeFDiagCursor,
        }[edge]


class HUDWindow(QWidget):
    """The floating panel. Owns HudView + chrome (backdrop, border, effects)."""

    resized_by_user = Signal()
    hidden_changed = Signal()

    def __init__(self, store, prefs: Prefs, parent=None):
        super().__init__(parent)
        self.store = store
        self.prefs = prefs
        self._theme: Theme = load_theme(prefs.theme, prefs)
        self._visible = True
        self._drag_pos: Optional[QPoint] = None
        self._resize_edge: Optional[int] = None
        self._resize_start: Optional[QRect] = None
        self._resize_mouse: Optional[QPoint] = None
        self._alt_bypass = False

        # NOTE: Qt.WindowDoesNotAcceptFocus would block all interaction on
        # Windows; the HUD stays a normal (clickable) tool window instead.
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                            Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)

        # content
        self.view = HudView(store, prefs, lambda: self._theme, self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.view)

        # effect overlays (non-interactive, painted above content)
        self._fx_host = _FxHost(self)
        self._fx_host.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self._apply_theme()

        # click-through
        self._alt_timer = QTimer(self)
        self._alt_timer.setInterval(120)
        self._alt_timer.timeout.connect(self._poll_click_through)
        self._apply_click_through()

        # sizing / position
        self._auto_size_pending = True
        prefs.on_change(self._on_pref_change)

    # -- theme -------------------------------------------------------------
    def _apply_theme(self):
        t = self._theme
        self.setStyleSheet(panel_stylesheet(t))
        # backdrop approximations Qt can't do natively:
        #  - material → translucent dark (handled in stylesheet)
        #  - solid/clear → colors in stylesheet
        self._rebuild_fx()

    def _rebuild_fx(self):
        t = self._theme
        for child in list(self._fx_host.findChildren(QWidget)):
            child.deleteLater()
        if t.effects.get("rain"):
            MatrixRain(t.qcolor("fg"), self._fx_host)
        if t.effects.get("scanlines"):
            ScanlinesOverlay(self._fx_host)
        if t.effects.get("vignette"):
            VignetteOverlay(self._fx_host)
        for child in self._fx_host.findChildren(QWidget):
            child.setGeometry(self._fx_host.rect())
            child.show()
        self._fx_host.update()

    # -- prefs ---------------------------------------------------------------
    def _on_pref_change(self, key: str, value):
        if key == "theme":
            self._theme = load_theme(self.prefs.theme, self.prefs)
            self._apply_theme()
            self.refresh()
        elif key == "opacity":
            self.setWindowOpacity(float(self.prefs.opacity))
        elif key == "clickThrough":
            self._apply_click_through()
        elif key in ("compact", "showChart", "showDevStats", "chartCost",
                     "language", "hiddenProviders", "showUnavailable",
                     "collapsedGroups", "rowOrder", "claudeResetCredits"):
            self.refresh()
        elif key in ("hudUserSized", "hudWidth", "hudHeight"):
            self._restore_size()

    def _apply_click_through(self):
        want = bool(self.prefs.click_through)
        if want:
            self._alt_timer.start()
        else:
            self._alt_timer.stop()
        self._update_mouse_through()

    def _poll_click_through(self):
        self._update_mouse_through()

    def _update_mouse_through(self):
        # Alt held → temporarily interactive so the HUD can be dragged / clicked
        through = bool(self.prefs.click_through) and not _alt_held()
        flag = Qt.WindowTransparentForInput
        if through and not (self.windowFlags() & flag):
            self.setWindowFlag(flag, True)
        elif not through and (self.windowFlags() & flag):
            self.setWindowFlag(flag, False)

    def set_click_through(self, on: bool):
        self.prefs.click_through = on

    # -- visibility ------------------------------------------------------------
    def toggle_visible(self):
        self._visible = not self._visible
        if self._visible:
            self.show()
            self.raise_()
        else:
            self.hide()
        self.hidden_changed.emit()

    @property
    def hud_visible(self) -> bool:
        return self._visible

    # -- sizing ------------------------------------------------------------------
    def refresh(self):
        self.view.refresh()
        self._auto_fit()

    def _auto_fit(self):
        if self.prefs.hud_user_sized:
            return
        # size to content: view sizeHint + padding
        self.view.adjustSize()
        w = max(MIN_WIDTH, self.view.sizeHint().width())
        h = max(MIN_HEIGHT, self.view.sizeHint().height())
        self.resize(int(w), int(h))

    def _restore_size(self):
        if self.prefs.hud_user_sized and self.prefs.hud_width >= MIN_WIDTH \
                and self.prefs.hud_height >= MIN_HEIGHT:
            self.resize(int(self.prefs.hud_width), int(self.prefs.hud_height))
        else:
            self._auto_fit()

    def mark_user_sized(self):
        self.prefs.hud_user_sized = True
        self.prefs.hud_width = float(self.width())
        self.prefs.hud_height = float(self.height())

    def reset_size(self):
        self.prefs.hud_user_sized = False
        self.prefs.hud_width = 0
        self.prefs.hud_height = 0
        self._auto_fit()

    # -- position ------------------------------------------------------------------
    def place_top_right(self):
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self.move(avail.right() - self.width() - 24, avail.top() + 24)

    def save_geometry(self):
        s = QSettings("AIUsageHUD", "AIUsageHUD")
        s.setValue("hud/pos", self.pos())
        s.setValue("hud/size", self.size())

    def restore_geometry(self):
        s = QSettings("AIUsageHUD", "AIUsageHUD")
        pos = s.value("hud/pos")
        size = s.value("hud/size")
        if pos is not None:
            self.move(pos)
        if size is not None and not self.prefs.hud_user_sized:
            self.resize(size)

    # -- mouse: drag / resize / click-through-aware -------------------------------
    def mousePressEvent(self, e: QMouseEvent):
        if e.button() != Qt.LeftButton:
            super().mousePressEvent(e)
            return
        edge = _ResizeEdge.at(e.position().toPoint(), self.size())
        if edge is not None:
            self._resize_edge = edge
            self._resize_start = self.geometry()
            self._resize_mouse = e.globalPosition().toPoint()
            return
        # background drag (children that don't accept the press propagate here)
        self._drag_pos = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
        e.accept()

    def mouseMoveEvent(self, e: QMouseEvent):
        if self._resize_edge is not None and self._resize_start is not None \
                and self._resize_mouse is not None:
            self._do_resize(e.globalPosition().toPoint())
            return
        if self._drag_pos is not None and (e.buttons() & Qt.LeftButton):
            self.move(e.globalPosition().toPoint() - self._drag_pos)
            return
        # cursor feedback near edges
        edge = _ResizeEdge.at(e.position().toPoint(), self.size())
        if edge is not None:
            self.setCursor(_ResizeEdge.cursor(edge))
        else:
            self.unsetCursor()
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e: QMouseEvent):
        if self._resize_edge is not None:
            self._resize_edge = None
            self._resize_start = None
            self._resize_mouse = None
            self.mark_user_sized()
            return
        if self._drag_pos is not None:
            self._drag_pos = None
            self._snap_to_screen()
            self.save_geometry()
        super().mouseReleaseEvent(e)

    def _do_resize(self, mouse: QPoint):
        assert self._resize_start is not None and self._resize_mouse is not None
        edge = self._resize_edge
        dx = mouse.x() - self._resize_mouse.x()
        dy = mouse.y() - self._resize_mouse.y()
        g = QRect(self._resize_start)
        if edge in (_ResizeEdge.E, _ResizeEdge.NE, _ResizeEdge.SE):
            g.setWidth(g.width() + dx)
        if edge in (_ResizeEdge.W, _ResizeEdge.NW, _ResizeEdge.SW):
            g.setLeft(g.left() + dx)
            g.setWidth(g.width() - dx)
        if edge in (_ResizeEdge.S, _ResizeEdge.SE, _ResizeEdge.SW):
            g.setHeight(g.height() + dy)
        if edge in (_ResizeEdge.N, _ResizeEdge.NE, _ResizeEdge.NW):
            g.setTop(g.top() + dy)
            g.setHeight(g.height() - dy)
        # enforce minimum by adjusting the anchored edges back
        if g.width() < MIN_WIDTH:
            if edge in (_ResizeEdge.W, _ResizeEdge.NW, _ResizeEdge.SW):
                g.setLeft(g.right() - MIN_WIDTH)
            g.setWidth(MIN_WIDTH)
        if g.height() < MIN_HEIGHT:
            if edge in (_ResizeEdge.N, _ResizeEdge.NE, _ResizeEdge.NW):
                g.setTop(g.bottom() - MIN_HEIGHT)
            g.setHeight(MIN_HEIGHT)
        # clamp to screen
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            g = g.intersected(QRect(avail.x(), avail.y(), avail.width(), avail.height()))
            if g.width() < MIN_WIDTH or g.height() < MIN_HEIGHT:
                g.setSize(QSize(max(MIN_WIDTH, g.width()), max(MIN_HEIGHT, g.height())))
        self.setGeometry(g)

    def _snap_to_screen(self):
        """Snap window edges to the nearest screen edge (14px threshold, 4px gap)."""
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        g = self.frameGeometry()
        nx, ny = g.x(), g.y()
        # left/right/top/bottom candidates
        if abs(g.left() - avail.left()) <= SNAP_THRESHOLD:
            nx = avail.left() + SNAP_GAP
        elif abs(g.right() - avail.right()) <= SNAP_THRESHOLD:
            nx = avail.right() - g.width() - SNAP_GAP
        if abs(g.top() - avail.top()) <= SNAP_THRESHOLD:
            ny = avail.top() + SNAP_GAP
        elif abs(g.bottom() - avail.bottom()) <= SNAP_THRESHOLD:
            ny = avail.bottom() - g.height() - SNAP_GAP
        if (nx, ny) != (g.x(), g.y()):
            self.move(nx, ny)
        # TODO: companion-window snapping (EnumWindows) — skipped, see SPEC §5.

    # -- chrome ---------------------------------------------------------------------
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fx_host.setGeometry(self.rect())

    def paintEvent(self, e):
        super().paintEvent(e)
