"""Fit-and-reflow helpers that operate on live ``TextBlkItem`` objects.

This module is the Qt-side complement to ``utils.textblock_align``.  It
handles the cases that require the full Qt item — widening narrow boxes and
shrinking font sizes — after the pure-data position solver has already pushed
blocks apart as far as geometry alone allows.

Architecture notes
------------------
* Only called on the **currently loaded page** (live items exist).
* All mutations go through the ``QUndoStack`` via ``ReflowAlignCommand``.
* Font-size changes use ``item.setRelFontSize`` (the same path used by
  ``fit_text_in_shape``), which rewrites Qt rich-text without touching the
  persisted ``TextBlock.rich_text``; ``updateBlkFormat()`` then syncs back.
* Box widening uses ``item.setRect`` (the same path used by manual resize).
* Neither path touches ``TextBlock`` directly; the undo command captures
  ``absBoundingRect`` before/after just like ``AutoLayoutCommand`` does.

>>> callable(ReflowAlignCommand.undo)
True
"""

from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple, TYPE_CHECKING

from qtpy.QtCore import QPointF, QRectF
from qtpy.QtGui import QTextCursor
from qtpy.QtWidgets import QUndoCommand

if TYPE_CHECKING:
    from ballontranslator.ui.text_engine.item import TextBlkItem
    from ballontranslator.ui.text_engine.editing.widgets import TransTextEdit
    from ballontranslator.utils.textblock import TextBlock

from ballontranslator.utils.config import AutoAlignConfig
from ballontranslator.utils.logger import logger as LOGGER
from ballontranslator.utils.textblock_align import compute_auto_align_deltas


# ---------------------------------------------------------------------------
# Geometric helpers
# ---------------------------------------------------------------------------

def _rects_overlap(r1: List[float], r2: List[float], gap: float) -> bool:
    """Return True when two [x, y, w, h] rects overlap after adding `gap`."""
    return not (
        r1[0] + r1[2] + gap <= r2[0]
        or r2[0] + r2[2] + gap <= r1[0]
        or r1[1] + r1[3] + gap <= r2[1]
        or r2[1] + r2[3] + gap <= r1[1]
    )


def _item_xywh(item: TextBlkItem) -> List[float]:
    r = item.absBoundingRect(qrect=True)
    return [r.x(), r.y(), r.width(), r.height()]


def _all_xywh(items: Sequence[TextBlkItem]) -> List[List[float]]:
    return [_item_xywh(it) for it in items]


def _any_collision(
    idx: int,
    rects: List[List[float]],
    gap: float,
) -> bool:
    r = rects[idx]
    for k, rk in enumerate(rects):
        if k == idx:
            continue
        if _rects_overlap(r, rk, gap):
            return True
    return False


# ---------------------------------------------------------------------------
# Widen-then-shrink reflow (single item)
# ---------------------------------------------------------------------------

def _widen_item(
    item: TextBlkItem,
    page_w: float,
    config: AutoAlignConfig,
    all_rects: List[List[float]],
    idx: int,
) -> bool:
    """Widen a narrow horizontal item to its target aspect ratio if possible.

    Returns True when the item was actually resized.
    """
    r = _item_xywh(item)
    w, h = r[2], r[3]
    if w <= 0 or h <= 0 or item.fontformat.vertical:
        return False

    aspect = w / h
    target_aspect = float(config.target_aspect_ratio)
    if aspect >= target_aspect:
        return False

    target_w = h * target_aspect
    max_w = max(float(config.min_box_width), min(target_w, page_w * config.max_box_width_ratio))
    if max_w <= w + 1:
        return False

    # Binary-search the largest width that does not introduce new overlaps,
    # trying centered, left-growing, and right-growing anchors.
    best_w: Optional[float] = None
    best_x: Optional[float] = None
    lo, hi = w, max_w
    cx = r[0] + w / 2
    right_edge = r[0] + w
    margin = float(config.page_margin)
    max_x_bound = page_w - margin

    def _find_non_colliding_x(width: float) -> Optional[float]:
        candidates = (
            cx - width / 2,
            right_edge - width,
            r[0],
        )
        old = all_rects[idx]
        try:
            for cand in candidates:
                trial_x = max(margin, min(cand, max_x_bound - width))
                all_rects[idx] = [trial_x, r[1], width, r[3]]
                if not _any_collision(idx, all_rects, float(config.min_gap)):
                    return trial_x
        finally:
            all_rects[idx] = old
        return None

    for _ in range(12):
        mid = (lo + hi) / 2
        trial_x = _find_non_colliding_x(mid)
        if trial_x is not None:
            best_w = mid
            best_x = trial_x
            lo = mid
        else:
            hi = mid
        if hi - lo < 1:
            break

    if best_w is None or best_x is None or best_w <= w + 1:
        return False

    new_rect = QRectF(best_x, r[1], best_w, r[3])
    item.setRect(new_rect, update_blk_rect=True)
    all_rects[idx] = [best_x, r[1], best_w, r[3]]
    return True


def _shrink_font_step(item: TextBlkItem, min_px: float) -> bool:
    """Shrink font size by one step toward `min_px`, returning True if changed."""
    current_px = item.minFontSize(to_px=True)
    if current_px <= min_px + 0.1:
        return False
    ratio = max(0.85, min(0.92, (min_px / current_px) ** 0.3))
    item.setRelFontSize(ratio, repaint_background=False)
    return True


def _shrink_font_to_fit(
    item: TextBlkItem,
    min_px: float,
) -> bool:
    """Shrink font size in steps until text fits in the item or hits the floor.

    Returns True when the font was changed.
    """
    from ballontranslator.ui.text_engine.bubble_layout import _ink_fits

    changed = False
    for _ in range(20):
        r = item.absBoundingRect(qrect=True)
        if _ink_fits(item.layout, r):
            break
        if not _shrink_font_step(item, min_px):
            break
        changed = True
    return changed


def _apply_deltas(
    items: Sequence[TextBlkItem],
    rects: List[List[float]],
    config: AutoAlignConfig,
    page_size: Optional[Tuple[int, int]],
) -> None:
    """Run position de-overlap on live items and update `rects` in place."""
    blocks = [it.blk for it in items]
    for it in items:
        it.blk._bounding_rect = it.absBoundingRect()
    deltas = compute_auto_align_deltas(blocks, config, page_size=page_size)
    for blk_idx, (dx, dy) in deltas.items():
        if blk_idx < len(items):
            item = items[blk_idx]
            item.blk.ensure_origin_point(rects[blk_idx])
            old = item.logical_position()
            item.set_logical_position(old + QPointF(dx, dy))
            rects[blk_idx] = _item_xywh(item)


# ---------------------------------------------------------------------------
# Full reflow pass on a list of live items
# ---------------------------------------------------------------------------

def reflow_items(
    items: Sequence[TextBlkItem],
    config: AutoAlignConfig,
    page_size: Optional[Tuple[int, int]] = None,
) -> Tuple[List[int], List[int]]:
    """Widen narrow items and shrink fonts to resolve overlap.

    Operates directly on the item objects (no undo wrapping here — the
    ``ReflowAlignCommand`` captures before/after state around this call).

    Returns ``(widened_indices, shrunk_indices)`` relative to ``items``.
    """
    if not items:
        return [], []

    page_w = float(page_size[0]) if page_size else 2000.0
    min_px = float(config.min_readable_font_px)
    gap = float(config.min_gap)

    rects = _all_xywh(items)
    widened: List[int] = []
    shrunk_set: set[int] = set()

    if config.place_outside and page_size is not None:
        target_w = float(config.outside_box_width)
        max_w = max(target_w, page_w * float(config.max_box_width_ratio))
        for idx, item in enumerate(items):
            r = rects[idx]
            item.blk.ensure_origin_point(r)
            if item.fontformat.vertical:
                item.setVertical(False)
            was_bubble = item.blk.bubble_layout
            if was_bubble:
                item.set_bubble_shape(item.blk.bubble_shape, False, QRectF(*r))
            desired_w = max(r[2], target_w)
            if r[2] > 0 and (desired_w > r[2] + 1 or was_bubble):
                # Set the new wider rectangle then squeeze height only so Qt
                # word-wraps into a readable horizontal box instead of shrinking
                # back into a narrow vertical column.
                new_rect = QRectF(r[0], r[1], desired_w, r[3])
                item.setRect(new_rect, update_blk_rect=True)
                item.squeezeBoundingRect(cond_on_alignment=True, repaint=False)
                r = _item_xywh(item)
                widened.append(idx)

            # Ensure the outside box is a horizontal rectangle (width > height)
            # rather than a tall vertical column when page width allows.
            for _ in range(3):
                if r[2] <= 0 or r[2] >= r[3] * 1.25 or r[2] >= max_w - 1:
                    break
                area = max(1.0, r[2] * r[3])
                horiz_w = min(
                    max_w,
                    max(desired_w, math.sqrt(area * 1.6), r[3] * 1.25),
                )
                if horiz_w <= r[2] + 1:
                    break
                item.setRect(QRectF(r[0], r[1], horiz_w, r[3]), update_blk_rect=True)
                item.squeezeBoundingRect(cond_on_alignment=True, repaint=False)
                r = _item_xywh(item)
                if idx not in widened:
                    widened.append(idx)

            rects[idx] = r
        _apply_deltas(items, rects, config, page_size)
        return widened, []

    # Pass 1: position de-overlap first so narrow boxes have room to widen.
    _apply_deltas(items, rects, config, page_size)

    # Pass 2: widen narrow horizontal items (gives text room to wrap nicely).
    for idx, item in enumerate(items):
        if _widen_item(item, page_w, config, rects, idx):
            widened.append(idx)
            # After widening, let Qt shrink/squeeze the bounding rect height
            # so text fills the new width naturally.
            item.squeezeBoundingRect(cond_on_alignment=False, repaint=False)
            rects[idx] = _item_xywh(item)

    if widened:
        _apply_deltas(items, rects, config, page_size)

    # Pass 3: shrink overflowing fonts on any remaining colliders, then
    # iteratively shrink+squeeze+re-separate stubborn colliders until clear
    # or at the readable font floor.
    for idx, item in enumerate(items):
        if _any_collision(idx, rects, gap) and _shrink_font_to_fit(item, min_px):
            shrunk_set.add(idx)
            item.squeezeBoundingRect(cond_on_alignment=False, repaint=False)
            rects[idx] = _item_xywh(item)

    for _ in range(10):
        colliders = [idx for idx in range(len(items)) if _any_collision(idx, rects, gap)]
        if not colliders:
            break
        any_shrunk = False
        for idx in colliders:
            item = items[idx]
            if _shrink_font_step(item, min_px):
                shrunk_set.add(idx)
                item.squeezeBoundingRect(cond_on_alignment=False, repaint=False)
                rects[idx] = _item_xywh(item)
                any_shrunk = True
        if not any_shrunk:
            break
        _apply_deltas(items, rects, config, page_size)

    return widened, sorted(shrunk_set)


def reflow_blocks(
    blocks: Sequence[TextBlock],
    config: AutoAlignConfig,
    page_size: Optional[Tuple[int, int]] = None,
    apply_autolayout: bool = False,
) -> int:
    """Batch-reflow a sequence of detached ``TextBlock`` objects using temporary items.

    Creates temporary ``TextBlkItem`` instances off-scene, runs ``reflow_items``,
    and syncs updated geometry, font sizes, and rich text back onto ``blocks``.

    When *apply_autolayout* is ``True``, ``fit_text_in_shape`` is additionally
    called on every bubble/koharu block after the reflow pass so that text is
    re-flowed into its balloon frame.  Legacy blocks that require the page image
    for mask extraction are silently skipped.

    Returns the number of modified blocks.
    """
    if not blocks:
        return 0

    from ballontranslator.ui.text_engine.item import TextBlkItem

    items = [TextBlkItem(blk, idx, render_effects=False) for idx, blk in enumerate(blocks)]
    try:
        before_rects = [it.absBoundingRect() for it in items]
        widened, shrunk = reflow_items(items, config, page_size=page_size)
        widened_set = set(widened)
        shrunk_set = set(shrunk)

        if apply_autolayout:
            from ballontranslator.ui.text_engine.bubble_layout import fit_text_in_shape
            from ballontranslator.utils.config import pcfg
            for it in items:
                blk = it.blk
                if (blk.bubble_layout or blk.det_model == 'koharu') and it.toPlainText().strip():
                    try:
                        fit_text_in_shape(
                            it,
                            auto_size=pcfg.let_fntsize_flag == 0,
                            use_bubble_frame=blk.bubble_layout,
                        )
                    except Exception:
                        pass  # skip items that cannot be laid out off-scene

        changed_count = 0
        for idx, it in enumerate(items):
            rect_changed = it.absBoundingRect() != before_rects[idx]
            if idx in widened_set or idx in shrunk_set or rect_changed:
                it.blk._bounding_rect = it.absBoundingRect()
                it._sync_block_xyxy()
                if idx in widened_set or idx in shrunk_set:
                    it.updateBlkFormat()
                    if it.blk.rich_text:
                        it.blk.rich_text = it.toHtml()
                changed_count += 1
        return changed_count
    finally:
        for it in items:
            it.geometry_controller.release_render_resources()
            it.deleteLater()


# ---------------------------------------------------------------------------
# Undoable command
# ---------------------------------------------------------------------------

class ReflowAlignCommand(QUndoCommand):
    """Undoable command that widens narrow boxes, repositions, and shrinks fonts.

    Wraps mutations in paired document ``beginEditBlock``/``endEditBlock``
    pairs to merge font-size changes into a single document undo step, just
    like ``AutoLayoutCommand``.

    >>> callable(ReflowAlignCommand.undo)
    True
    """

    def __init__(
        self,
        items: Sequence[TextBlkItem],
        editors: Sequence[TransTextEdit],
        config: AutoAlignConfig,
        page_size: Optional[Tuple[int, int]],
    ) -> None:
        super().__init__()
        self.items = list(items)
        self.editors = list(editors)

        # Snapshot before state.
        self.before_rects = [item.absBoundingRect(qrect=True) for item in items]
        self.before_sizes = [item.fontformat.font_size for item in items]
        self.before_bubble_layouts = [item.blk.bubble_layout for item in items]
        self.before_verticals = [item.fontformat.vertical for item in items]
        before_steps = [
            (item.document().availableUndoSteps(), ed.document().availableUndoSteps())
            for item, ed in zip(items, editors)
        ]

        # Save and set replaying flag so document history is recorded as undo steps.
        replaying_saved = [
            (item.in_redo_undo, ed.in_redo_undo) for item, ed in zip(items, editors)
        ]
        for item, ed in zip(items, editors):
            item.in_redo_undo = ed.in_redo_undo = True

        cursors = [
            (QTextCursor(item.document()), QTextCursor(ed.document()))
            for item, ed in zip(items, editors)
        ]
        for ic, ec in cursors:
            ic.beginEditBlock()
            ec.beginEditBlock()

        try:
            self.widened, self.shrunk = reflow_items(items, config, page_size=page_size)
        finally:
            for ic, ec in cursors:
                ic.endEditBlock()
                ec.endEditBlock()
            for (item, ed), (ir, er) in zip(zip(items, editors), replaying_saved):
                item.in_redo_undo = ir
                ed.in_redo_undo = er
                item.updateUndoSteps()
                ed.updateUndoSteps()

        # Snapshot after state.
        self.after_rects = [item.absBoundingRect(qrect=True) for item in items]
        self.after_sizes = [item.fontformat.font_size for item in items]
        self.after_bubble_layouts = [item.blk.bubble_layout for item in items]
        self.after_verticals = [item.fontformat.vertical for item in items]
        self.changed: List[Tuple[bool, bool]] = [
            (
                item.old_undo_steps != before_steps[i][0],
                ed.old_undo_steps != before_steps[i][1],
            )
            for i, (item, ed) in enumerate(zip(items, editors))
        ]

        self.initial_redo = True
        no_change = (
            self.after_rects == self.before_rects
            and self.after_sizes == self.before_sizes
            and self.after_bubble_layouts == self.before_bubble_layouts
            and self.after_verticals == self.before_verticals
        )
        self.setObsolete(no_change)

    def _restore(
        self,
        rects: List[QRectF],
        sizes: List[float],
        bubble_layouts: List[bool],
        verticals: List[bool],
        redo: bool,
    ) -> None:
        for item, ed, rect, size, bubble_layout, vertical, (ic, ec) in zip(
            self.items,
            self.editors,
            rects,
            sizes,
            bubble_layouts,
            verticals,
            self.changed,
        ):
            replaying = item.in_redo_undo, ed.in_redo_undo
            item.in_redo_undo = ed.in_redo_undo = True
            try:
                item.fontformat.font_size = size
                if item.fontformat.vertical != vertical:
                    item.setVertical(vertical)
                if item.blk.bubble_layout != bubble_layout and (
                    not bubble_layout or item.blk.bubble_shape is not None
                ):
                    item.set_bubble_shape(item.blk.bubble_shape, bubble_layout, rect)
                for target, changed in zip((item, ed), (ic, ec)):
                    if changed:
                        if redo:
                            target.document().redo()
                        else:
                            target.document().undo()
                item.setRect(rect)
            finally:
                item.in_redo_undo, ed.in_redo_undo = replaying
                item.updateUndoSteps()
                ed.updateUndoSteps()

    def redo(self) -> None:
        if self.initial_redo:
            self.initial_redo = False
            return
        self._restore(
            self.after_rects,
            self.after_sizes,
            self.after_bubble_layouts,
            self.after_verticals,
            True,
        )

    def undo(self) -> None:
        self._restore(
            self.before_rects,
            self.before_sizes,
            self.before_bubble_layouts,
            self.before_verticals,
            False,
        )
