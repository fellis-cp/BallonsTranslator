"""Canvas item rendering a straight callout pointer from a TextBlkItem to its origin."""

from __future__ import annotations

import colorsys
import math
from typing import Optional, Sequence

from qtpy.QtCore import QPointF, QRectF, Qt, Signal
from qtpy.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from qtpy.QtWidgets import QGraphicsItem, QGraphicsObject, QMenu

_DEFAULT_POINTER_RGB = (30, 147, 229)
_DEFAULT_LINE_WIDTH = 2.2
_HALO_COLOR = QColor(255, 255, 255, 220)
_CIRCLE_RADIUS = 9.0
_ARROW_LENGTH = 9.0
_ARROW_HALF_WIDTH = 4.5
_MIN_DISTANCE_FROM_BOX = 6.0
_GOLDEN_RATIO_CONJUGATE = 0.6180339887498949


def origin_pointer_color_for_index(idx: int) -> list[int]:
    """Return a unique, bright RGB color for the origin pointer at *idx*.

    Uses golden-ratio hue stepping so consecutive blocks stay maximally
    distinct while keeping blues/purples bright and yellows rich against the
    white halo.

    >>> c0 = origin_pointer_color_for_index(0)
    >>> c1 = origin_pointer_color_for_index(1)
    >>> len(c0) == 3 and c0 != c1 and all(0 <= ch <= 255 for ch in c0)
    True
    """
    i = max(0, int(idx))
    hue = (i * _GOLDEN_RATIO_CONJUGATE) % 1.0
    sat = 0.74 if 0.58 <= hue <= 0.76 else 0.90
    val = 0.94 if 0.12 <= hue <= 0.24 else 1.0
    r, g, b = colorsys.hsv_to_rgb(hue, sat, val)
    return [int(round(r * 255)), int(round(g * 255)), int(round(b * 255))]


def compute_origin_pointer_geometry(
    box_rect: QRectF,
    origin_xy: Sequence[float],
) -> Optional[tuple[QPointF, QPointF]]:
    """Compute `(p0, p1)` for a straight pointer from `box_rect` to `origin_xy`.

    *p0* is the midpoint of the nearest box edge; *p1* is the origin point.
    Returns `None` when `origin_xy` lies inside or immediately adjacent to `box_rect`.

    >>> res = compute_origin_pointer_geometry(QRectF(200, 100, 100, 80), [40.0, 40.0])
    >>> res is not None
    True
    """
    if box_rect.isEmpty() or len(origin_xy) < 2:
        return None
    ox, oy = float(origin_xy[0]), float(origin_xy[1])
    p1 = QPointF(ox, oy)
    if box_rect.adjusted(
        -_MIN_DISTANCE_FROM_BOX,
        -_MIN_DISTANCE_FROM_BOX,
        _MIN_DISTANCE_FROM_BOX,
        _MIN_DISTANCE_FROM_BOX,
    ).contains(p1):
        return None

    edges = (
        QPointF(box_rect.left(), box_rect.center().y()),
        QPointF(box_rect.right(), box_rect.center().y()),
        QPointF(box_rect.center().x(), box_rect.top()),
        QPointF(box_rect.center().x(), box_rect.bottom()),
    )
    p0 = min(edges, key=lambda e: math.hypot(ox - e.x(), oy - e.y()))
    dist = math.hypot(ox - p0.x(), oy - p0.y())
    if dist < 1.0:
        return None

    return p0, p1


class OriginPointerItem(QGraphicsObject):
    """Straight arrow + circle marker pointing to a block's original location.

    When origin pointers are visible the circle is draggable: press inside
    the circle and drag to reposition the origin.  Right-clicking the circle
    shows a small context menu with a *Reset to auto-detected* action.

    Signals emitted in item-parent (scene page) coordinates:
      - ``origin_drag_finished(new_x, new_y)`` – after a successful drag commit.
      - ``origin_reset_requested()``            – when the user picks *Reset*.
    """

    origin_drag_finished = Signal(float, float)
    origin_reset_requested = Signal()

    _DRAG_CIRCLE_SCALE = 2.0  # hit-radius multiplier for easier grabbing

    def __init__(self, parent: Optional[QGraphicsItem] = None) -> None:
        super().__init__(parent)
        self.setZValue(-0.5)
        self.setAcceptedMouseButtons(
            Qt.MouseButton.LeftButton | Qt.MouseButton.RightButton
        )
        self.setAcceptHoverEvents(True)
        self._curve_path = QPainterPath()
        self._arrow_poly = QPolygonF()
        self._origin = QPointF()
        self._bounds = QRectF()
        self._color = QColor(*_DEFAULT_POINTER_RGB, 235)
        self._line_width = _DEFAULT_LINE_WIDTH
        self._circle_radius = _CIRCLE_RADIUS
        self._last_box_rect = QRectF()
        self._last_origin_xy: Optional[Sequence[float]] = None
        # drag state
        self._dragging = False
        self._drag_start_scene: Optional[QPointF] = None
        self._drag_start_origin: Optional[QPointF] = None
        self.hide()

    def set_color(self, rgb: Sequence[int]) -> None:
        """Set the pointer stroke/marker RGB color."""
        if len(rgb) < 3:
            return
        new_color = QColor(int(rgb[0]), int(rgb[1]), int(rgb[2]), 235)
        if new_color != self._color:
            self._color = new_color
            if self.isVisible():
                self.update()

    def set_line_width(self, width: float) -> None:
        """Set the pointer stroke thickness in pixels."""
        clamped = max(0.5, min(12.0, float(width)))
        if abs(clamped - self._line_width) < 1e-6:
            return
        self._line_width = clamped
        if self.isVisible() and self._last_origin_xy is not None:
            self.sync(self._last_box_rect, self._last_origin_xy, True)

    def boundingRect(self) -> QRectF:
        return self._bounds

    def sync(
        self,
        box_rect: QRectF,
        origin_xy: Optional[Sequence[float]],
        visible: bool,
    ) -> None:
        self._last_box_rect = QRectF(box_rect)
        self._last_origin_xy = list(origin_xy) if origin_xy is not None else None
        if not visible or origin_xy is None:
            if self.isVisible():
                self.prepareGeometryChange()
                self._bounds = QRectF()
                self.hide()
            return

        geom = compute_origin_pointer_geometry(box_rect, origin_xy)
        if geom is None:
            if self.isVisible():
                self.prepareGeometryChange()
                self._bounds = QRectF()
                self.hide()
            return

        p0, p1 = geom
        tx = p1.x() - p0.x()
        ty = p1.y() - p0.y()
        tlen = max(1e-3, math.hypot(tx, ty))
        ux, uy = tx / tlen, ty / tlen
        px, py = -uy, ux

        scale = max(0.75, min(2.2, self._line_width / _DEFAULT_LINE_WIDTH))
        circle_r = _CIRCLE_RADIUS * scale
        arrow_len = _ARROW_LENGTH * scale
        arrow_hw = _ARROW_HALF_WIDTH * scale

        # Stop the arrow tip at the rim of the origin circle.
        tip = QPointF(p1.x() - ux * circle_r, p1.y() - uy * circle_r)
        base = QPointF(tip.x() - ux * arrow_len, tip.y() - uy * arrow_len)
        left_wing = QPointF(base.x() + px * arrow_hw, base.y() + py * arrow_hw)
        right_wing = QPointF(base.x() - px * arrow_hw, base.y() - py * arrow_hw)

        line = QPainterPath(p0)
        line.lineTo(base)

        arrow = QPolygonF([tip, left_wing, right_wing])
        circle_rect = QRectF(
            p1.x() - circle_r,
            p1.y() - circle_r,
            circle_r * 2.0,
            circle_r * 2.0,
        )
        pad = self._line_width + 4.0
        bounds = line.boundingRect().united(arrow.boundingRect()).united(circle_rect).adjusted(-pad, -pad, pad, pad)

        self.prepareGeometryChange()
        self._curve_path = line
        self._arrow_poly = arrow
        self._origin = p1
        self._circle_radius = circle_r
        self._bounds = bounds
        self.setPos(0.0, 0.0)
        self.show()
        self.update()

    def paint(self, painter: QPainter, option, widget=None) -> None:
        if self._bounds.isEmpty():
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        pen_style = Qt.PenStyle.SolidLine
        cap_style = Qt.PenCapStyle.RoundCap
        join_style = Qt.PenJoinStyle.RoundJoin
        w = self._line_width

        # White halo for contrast over dark or busy artwork.
        painter.setPen(QPen(_HALO_COLOR, w + 2.3, pen_style, cap_style, join_style))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(self._curve_path)

        painter.setPen(QPen(self._color, w, pen_style, cap_style, join_style))
        painter.drawPath(self._curve_path)

        # Arrowhead pointing toward the origin circle.
        painter.setPen(QPen(_HALO_COLOR, 1.5, pen_style, cap_style, join_style))
        painter.setBrush(self._color)
        painter.drawPolygon(self._arrow_poly)

        # Origin circle marker – fill with a highlight tint while dragging.
        fill = QColor(200, 230, 255, 240) if self._dragging else QColor(255, 255, 255, 240)
        painter.setPen(QPen(self._color, max(1.2, w * 0.9), pen_style))
        painter.setBrush(fill)
        painter.drawEllipse(self._origin, self._circle_radius, self._circle_radius)

        painter.restore()

    # ------------------------------------------------------------------
    # Hit-testing helpers
    # ------------------------------------------------------------------

    def _hit_circle(self, local_pos: QPointF) -> bool:
        """Return True when *local_pos* is within the draggable circle."""
        hit_r = self._circle_radius * self._DRAG_CIRCLE_SCALE
        dx = local_pos.x() - self._origin.x()
        dy = local_pos.y() - self._origin.y()
        return math.hypot(dx, dy) <= hit_r

    def shape(self) -> QPainterPath:
        """Only the circle is interactive; the arrow line is display-only."""
        path = QPainterPath()
        hit_r = self._circle_radius * self._DRAG_CIRCLE_SCALE
        path.addEllipse(self._origin, hit_r, hit_r)
        return path

    # ------------------------------------------------------------------
    # Hover – change cursor over the circle
    # ------------------------------------------------------------------

    def hoverMoveEvent(self, event) -> None:
        if self._hit_circle(event.pos()):
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.unsetCursor()
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event) -> None:
        self.unsetCursor()
        super().hoverLeaveEvent(event)

    # ------------------------------------------------------------------
    # Drag – left-button press on the circle starts repositioning
    # ------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._hit_circle(event.pos())
            and self.isVisible()
        ):
            self._dragging = True
            self._drag_start_scene = QPointF(event.scenePos())
            self._drag_start_origin = QPointF(self._origin)
            event.accept()
            self.update()
            return
        # Right-click is handled in contextMenuEvent; propagate others.
        event.ignore()

    def mouseMoveEvent(self, event) -> None:
        if not self._dragging:
            event.ignore()
            return
        delta = event.scenePos() - self._drag_start_scene
        new_origin = self._drag_start_origin + delta
        # Preview: update the displayed geometry without touching blk.origin_point.
        self._update_preview(new_origin)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if not self._dragging or event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        delta = event.scenePos() - self._drag_start_scene
        new_origin = self._drag_start_origin + delta
        self._dragging = False
        self._drag_start_scene = None
        self._drag_start_origin = None
        # Map the dropped point to parent (scene page) coordinates.  The item
        # sits at pos (0, 0) inside its parent, so local == parent coords.
        parent = self.parentItem()
        if parent is not None:
            scene_pt = self.mapToItem(parent, new_origin)
        else:
            scene_pt = self.mapToScene(new_origin)
        self.origin_drag_finished.emit(float(scene_pt.x()), float(scene_pt.y()))
        event.accept()

    # ------------------------------------------------------------------
    # Right-click – reset context menu
    # ------------------------------------------------------------------

    def contextMenuEvent(self, event) -> None:
        if not self._hit_circle(event.pos()):
            event.ignore()
            return
        menu = QMenu()
        reset_act = menu.addAction(self.tr('Reset to auto-detected position'))
        chosen = menu.exec(event.screenPos().toPoint())
        if chosen is reset_act:
            self.origin_reset_requested.emit()
        event.accept()

    # ------------------------------------------------------------------
    # Preview helper (live update during drag without committing)
    # ------------------------------------------------------------------

    def _update_preview(self, new_local_origin: QPointF) -> None:
        """Redraw the pointer pointing to *new_local_origin* (item-local coords)."""
        # Map local back to the scene-page coordinate that sync() expects.
        parent = self.parentItem()
        if parent is not None:
            page_pt = self.mapToItem(parent, new_local_origin)
        else:
            page_pt = self.mapToScene(new_local_origin)
        origin_xy = [page_pt.x(), page_pt.y()]

        box_rect = self._last_box_rect
        geom = compute_origin_pointer_geometry(box_rect, origin_xy)
        if geom is None:
            return

        p0, p1 = geom
        tx = p1.x() - p0.x()
        ty = p1.y() - p0.y()
        tlen = max(1e-3, math.hypot(tx, ty))
        ux, uy = tx / tlen, ty / tlen
        px, py = -uy, ux

        scale = max(0.75, min(2.2, self._line_width / _DEFAULT_LINE_WIDTH))
        circle_r = _CIRCLE_RADIUS * scale
        arrow_len = _ARROW_LENGTH * scale
        arrow_hw = _ARROW_HALF_WIDTH * scale

        tip = QPointF(p1.x() - ux * circle_r, p1.y() - uy * circle_r)
        base = QPointF(tip.x() - ux * arrow_len, tip.y() - uy * arrow_len)
        left_wing = QPointF(base.x() + px * arrow_hw, base.y() + py * arrow_hw)
        right_wing = QPointF(base.x() - px * arrow_hw, base.y() - py * arrow_hw)

        line = QPainterPath(p0)
        line.lineTo(base)
        arrow = QPolygonF([tip, left_wing, right_wing])
        circle_rect = QRectF(
            p1.x() - circle_r, p1.y() - circle_r,
            circle_r * 2.0, circle_r * 2.0,
        )
        pad = self._line_width + 4.0
        bounds = (
            line.boundingRect()
            .united(arrow.boundingRect())
            .united(circle_rect)
            .adjusted(-pad, -pad, pad, pad)
        )

        self.prepareGeometryChange()
        self._curve_path = line
        self._arrow_poly = arrow
        self._origin = p1
        self._circle_radius = circle_r
        self._bounds = bounds
        self.update()
