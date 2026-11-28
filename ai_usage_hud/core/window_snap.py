"""Magnetic window snapping — port of PhosphorCore/WindowSnap.swift.

Axis-aligned rectangles. NOTE: the Swift original uses AppKit coordinates
(origin bottom-left, y up); this port uses top-left origin logical pixels
(Windows convention). The algorithm is origin-agnostic — callers pass
consistent rects, so no behavioural difference.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence


@dataclass(frozen=True)
class SnapRect:
    x: float
    y: float
    width: float
    height: float

    @property
    def min_x(self) -> float: return self.x
    @property
    def min_y(self) -> float: return self.y
    @property
    def max_x(self) -> float: return self.x + self.width
    @property
    def max_y(self) -> float: return self.y + self.height

    # camelCase aliases matching the Swift field names.
    @property
    def minX(self): return self.min_x  # noqa: N802
    @property
    def minY(self): return self.min_y  # noqa: N802
    @property
    def maxX(self): return self.max_x  # noqa: N802
    @property
    def maxY(self): return self.max_y  # noqa: N802

    def offset(self, dx: float, dy: float) -> "SnapRect":
        return SnapRect(x=self.x + dx, y=self.y + dy,
                        width=self.width, height=self.height)


@dataclass(frozen=True)
class SnapConfig:
    threshold: float = 14
    gap: float = 4


class WindowSnap:
    @staticmethod
    def snap(frame: SnapRect,
             visible_screen: SnapRect,
             companions: Sequence[SnapRect] = (),
             config: Optional[SnapConfig] = None,
             bypass: bool = False) -> SnapRect:
        """If `bypass` is true (modifier key held), `frame` is returned
        unchanged."""
        if bypass:
            return frame
        config = config or SnapConfig()
        dx: Optional[float] = None
        dy: Optional[float] = None

        def consider(delta: float, axis: list) -> None:
            if abs(delta) > config.threshold:
                return
            if axis[0] is None or abs(delta) < abs(axis[0]):
                axis[0] = delta

        xaxis, yaxis = [None], [None]
        g = config.gap
        consider(visible_screen.min_x + g - frame.min_x, xaxis)
        consider(visible_screen.max_x - g - frame.max_x, xaxis)
        consider(visible_screen.min_y + g - frame.min_y, yaxis)
        consider(visible_screen.max_y - g - frame.max_y, yaxis)

        for c in companions:
            # Adjacent edges: left-to-right, right-to-left, bottom-to-top,
            # top-to-bottom.
            consider(c.max_x + g - frame.min_x, xaxis)
            consider(c.min_x - g - frame.max_x, xaxis)
            consider(c.max_y + g - frame.min_y, yaxis)
            consider(c.min_y - g - frame.max_y, yaxis)
            # Alignment: left-to-left, right-to-right, bottom-to-bottom,
            # top-to-top.
            consider(c.min_x - frame.min_x, xaxis)
            consider(c.max_x - frame.max_x, xaxis)
            consider(c.min_y - frame.min_y, yaxis)
            consider(c.max_y - frame.max_y, yaxis)

        return frame.offset(dx=xaxis[0] or 0.0, dy=yaxis[0] or 0.0)
