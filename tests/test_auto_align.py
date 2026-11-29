"""Tests for automatic textbox de-overlapping, alignment, config, and dialog."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from ballontranslator.utils.bubble_shape import BubbleShape
from ballontranslator.utils.config import AutoAlignConfig, pcfg
from ballontranslator.utils.textblock import TextBlock
from ballontranslator.utils.textblock_align import (
    apply_auto_align_to_blocks,
    apply_auto_align_to_project,
    compute_auto_align_deltas,
    get_block_rect,
)


def _rects_overlap(r1: list[int], r2: list[int], min_gap: int = 0) -> bool:
    return not (
        r1[0] + r1[2] + min_gap <= r2[0]
        or r2[0] + r2[2] + min_gap <= r1[0]
        or r1[1] + r1[3] + min_gap <= r2[1]
        or r2[1] + r2[3] + min_gap <= r1[1]
    )


def test_auto_align_config_sanitizes_invalid_values() -> None:
    cfg = AutoAlignConfig(
        min_gap=-5,
        page_margin=999,
        align_axes='yes',
        align_tolerance=10,
        reflow='no',
        min_readable_font_px=2,
        min_box_width=5,
        max_box_width_ratio=1.5,
        target_aspect_ratio=0.01,
        origin_pointer_color=[300, -1, 10],
        origin_pointer_width=99.0,
    )
    assert cfg.min_gap == 8
    assert cfg.page_margin == 4
    assert cfg.align_axes is True
    assert cfg.align_tolerance == 10
    assert cfg.reflow is True
    assert cfg.min_readable_font_px == 10
    assert cfg.min_box_width == 80
    assert cfg.max_box_width_ratio == 0.9
    assert cfg.target_aspect_ratio == 0.6
    assert cfg.origin_pointer_color == [30, 147, 229]
    assert cfg.origin_pointer_width == 2.2


def test_separates_vertically_overlapping_blocks() -> None:
    b1 = TextBlock(xyxy=[100, 100, 220, 160], _bounding_rect=[100, 100, 120, 60])
    b2 = TextBlock(xyxy=[100, 130, 220, 190], _bounding_rect=[100, 130, 120, 60])
    cfg = AutoAlignConfig(min_gap=10, align_axes=False)

    moved = apply_auto_align_to_blocks([b1, b2], cfg, page_size=(800, 1000))
    assert moved == 2
    r1 = get_block_rect(b1)
    r2 = get_block_rect(b2)
    assert not _rects_overlap(r1, r2, min_gap=8)


def test_separates_horizontally_overlapping_blocks() -> None:
    b1 = TextBlock(xyxy=[100, 100, 200, 220], _bounding_rect=[100, 100, 100, 120])
    b2 = TextBlock(xyxy=[170, 100, 270, 220], _bounding_rect=[170, 100, 100, 120])
    cfg = AutoAlignConfig(min_gap=12, align_axes=False)

    moved = apply_auto_align_to_blocks([b1, b2], cfg, page_size=(800, 1000))
    assert moved == 2
    r1 = get_block_rect(b1)
    r2 = get_block_rect(b2)
    assert not _rects_overlap(r1, r2, min_gap=10)


def test_separates_cluster_within_page_bounds() -> None:
    blocks = [
        TextBlock(xyxy=[10, 10, 110, 70], _bounding_rect=[10, 10, 100, 60]),
        TextBlock(xyxy=[20, 30, 120, 90], _bounding_rect=[20, 30, 100, 60]),
        TextBlock(xyxy=[30, 50, 130, 110], _bounding_rect=[30, 50, 100, 60]),
    ]
    cfg = AutoAlignConfig(min_gap=8, page_margin=4, align_axes=False)

    moved = apply_auto_align_to_blocks(blocks, cfg, page_size=(500, 500))
    assert moved >= 2
    rects = [get_block_rect(b) for b in blocks]
    for rect in rects:
        assert rect[0] >= 4
        assert rect[1] >= 4
        assert rect[0] + rect[2] <= 496
        assert rect[1] + rect[3] <= 496
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            assert not _rects_overlap(rects[i], rects[j], min_gap=6)


def test_align_nearby_centers_snaps_without_creating_overlap() -> None:
    b1 = TextBlock(xyxy=[100, 100, 200, 150], _bounding_rect=[100, 100, 100, 50])
    b2 = TextBlock(xyxy=[112, 165, 212, 215], _bounding_rect=[112, 165, 100, 50])
    cfg = AutoAlignConfig(min_gap=8, align_axes=True, align_tolerance=24)

    moved = apply_auto_align_to_blocks([b1, b2], cfg, page_size=(800, 1000))
    assert moved == 2
    r1 = get_block_rect(b1)
    r2 = get_block_rect(b2)
    cx1 = r1[0] + r1[2] / 2
    cx2 = r2[0] + r2[2] / 2
    assert abs(cx1 - cx2) <= 1.0
    assert not _rects_overlap(r1, r2, min_gap=8)


def test_bubble_shape_moves_with_block_when_bounding_rect_was_none() -> None:
    shape1 = BubbleShape.rectangle((50.0, 50.0, 100.0, 60.0))
    shape2 = BubbleShape.rectangle((50.0, 70.0, 100.0, 60.0))
    b1 = TextBlock(xyxy=[50, 50, 150, 110], bubble_shape=shape1, bubble_layout=True)
    b2 = TextBlock(xyxy=[50, 70, 150, 130], bubble_shape=shape2, bubble_layout=True)

    moved = apply_auto_align_to_blocks([b1, b2], AutoAlignConfig(min_gap=10))
    assert moved == 2
    assert b1.bubble_shape is not None and b2.bubble_shape is not None
    assert list(map(int, b1.bubble_shape.frame)) == b1._bounding_rect
    assert list(map(int, b2.bubble_shape.frame)) == b2._bounding_rect


def test_skips_zero_sized_blocks_and_handles_rotated_blocks() -> None:
    empty = TextBlock(xyxy=[0, 0, 0, 0], _bounding_rect=[0, 0, 0, 0])
    r1 = TextBlock(xyxy=[100, 100, 200, 140], _bounding_rect=[100, 100, 100, 40], angle=45)
    r2 = TextBlock(xyxy=[100, 120, 200, 160], _bounding_rect=[100, 120, 100, 40], angle=45)

    deltas = compute_auto_align_deltas([empty, r1, r2], AutoAlignConfig(min_gap=8))
    assert 0 not in deltas
    assert 1 in deltas or 2 in deltas


def test_batch_apply_auto_align_to_project(tmp_path: Path) -> None:
    for name in ('p1.png', 'p2.png'):
        Image.new('RGB', (600, 800), color='white').save(tmp_path / name)

    proj = SimpleNamespace(
        directory=str(tmp_path),
        current_img=None,
        img_array=None,
        pages={
            'p1.png': [
                TextBlock(xyxy=[50, 50, 150, 110], _bounding_rect=[50, 50, 100, 60]),
                TextBlock(xyxy=[50, 70, 150, 130], _bounding_rect=[50, 70, 100, 60]),
            ],
            'p2.png': [
                TextBlock(xyxy=[50, 50, 150, 110], _bounding_rect=[50, 50, 100, 60]),
                TextBlock(xyxy=[50, 200, 150, 260], _bounding_rect=[50, 200, 100, 60]),
            ],
        },
    )

    changed_pages, changed_blocks = apply_auto_align_to_project(
        proj,
        AutoAlignConfig(min_gap=10, align_axes=False),
    )
    assert changed_pages == 1
    assert changed_blocks == 2
    assert not _rects_overlap(
        get_block_rect(proj.pages['p1.png'][0]),
        get_block_rect(proj.pages['p1.png'][1]),
        min_gap=8,
    )


def test_auto_align_dialog_smoke() -> None:
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from qtpy.QtWidgets import QApplication
    from ballontranslator.ui.auto_align_dialog import AutoAlignDialog

    app = QApplication.instance() or QApplication([])
    assert app is not None

    original = AutoAlignConfig(
        min_gap=pcfg.auto_align.min_gap,
        page_margin=pcfg.auto_align.page_margin,
        align_axes=pcfg.auto_align.align_axes,
        align_tolerance=pcfg.auto_align.align_tolerance,
        reflow=pcfg.auto_align.reflow,
        min_readable_font_px=pcfg.auto_align.min_readable_font_px,
        min_box_width=pcfg.auto_align.min_box_width,
        max_box_width_ratio=pcfg.auto_align.max_box_width_ratio,
        target_aspect_ratio=pcfg.auto_align.target_aspect_ratio,
    )
    dialog = AutoAlignDialog()
    try:
        dialog.min_gap_spin.setValue(16)
        dialog.page_margin_spin.setValue(12)
        dialog.align_axes_check.setChecked(False)
        assert not dialog.align_tolerance_spin.isEnabled()

        dialog.reflow_check.setChecked(False)
        assert not dialog.min_font_spin.isEnabled()
        assert not dialog.min_box_width_spin.isEnabled()
        assert not dialog.target_aspect_spin.isEnabled()

        dialog.reflow_check.setChecked(True)
        assert dialog.min_font_spin.isEnabled()
        dialog.min_font_spin.setValue(12)
        dialog.min_box_width_spin.setValue(100)
        dialog.target_aspect_spin.setValue(0.85)

        current_calls = []
        all_calls = []
        dialog.apply_current_requested.connect(lambda: current_calls.append(True))
        dialog.apply_all_requested.connect(lambda: all_calls.append(True))

        dialog.current_page_btn.click()
        dialog.all_pages_btn.click()

        assert len(current_calls) == 1
        assert len(all_calls) == 1
        assert pcfg.auto_align.min_gap == 16
        assert pcfg.auto_align.page_margin == 12
        assert pcfg.auto_align.align_axes is False
        assert pcfg.auto_align.reflow is True
        assert pcfg.auto_align.min_readable_font_px == 12
        assert pcfg.auto_align.min_box_width == 100
        assert pcfg.auto_align.target_aspect_ratio == pytest.approx(0.85)

        dialog.reset_btn.click()
        defaults = AutoAlignConfig()
        assert dialog.min_gap_spin.value() == defaults.min_gap
        assert dialog.page_margin_spin.value() == defaults.page_margin
        assert dialog.align_axes_check.isChecked() is defaults.align_axes
        assert dialog.align_tolerance_spin.value() == defaults.align_tolerance
        assert dialog.reflow_check.isChecked() is defaults.reflow
        assert dialog.min_font_spin.value() == defaults.min_readable_font_px
        assert dialog.min_box_width_spin.value() == defaults.min_box_width
        assert dialog.target_aspect_spin.value() == pytest.approx(defaults.target_aspect_ratio)
        assert pcfg.auto_align.min_gap == defaults.min_gap
    finally:
        pcfg.auto_align = original
        dialog.close()
        dialog.deleteLater()


def test_reflow_align_command_widens_separates_and_undoes() -> None:
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from qtpy.QtWidgets import QApplication
    from ballontranslator.ui.text_engine.editing.reflow_align import ReflowAlignCommand
    from ballontranslator.ui.text_engine.editing.widgets import TransTextEdit
    from ballontranslator.ui.text_engine.item import TextBlkItem
    from ballontranslator.utils.fontformat import FontFormat

    app = QApplication.instance() or QApplication([])
    assert app is not None

    def make_item(idx: int, rect: list[int], text: str, font_size: float = 20.0) -> tuple[TextBlkItem, TransTextEdit]:
        x, y, w, h = rect
        blk = TextBlock(
            xyxy=[x, y, x + w, y + h],
            _bounding_rect=[x, y, w, h],
            translation=text,
            fontformat=FontFormat(font_size=font_size, vertical=False),
        )
        item = TextBlkItem(blk, idx)
        editor = TransTextEdit(idx, None)
        editor.setPlainText(text)
        return item, editor

    # Narrow box with room to widen, plus an overlapping pair on a 600x800 page.
    item1, ed1 = make_item(0, [100, 100, 40, 140], 'Narrow box with wrapped words')
    item2, ed2 = make_item(1, [300, 100, 120, 60], 'Second box')
    item3, ed3 = make_item(2, [300, 130, 120, 60], 'Third box')
    try:
        before_r1 = item1.absBoundingRect(qrect=True)
        before_r2 = item2.absBoundingRect(qrect=True)
        before_r3 = item3.absBoundingRect(qrect=True)
        before_s1 = item1.fontformat.font_size

        cfg = AutoAlignConfig(min_gap=10, page_margin=4, align_axes=False, reflow=True, target_aspect_ratio=0.6)
        cmd = ReflowAlignCommand([item1, item2, item3], [ed1, ed2, ed3], cfg, page_size=(600, 800))
        assert not cmd.isObsolete()
        assert 0 in cmd.widened

        after_r1 = item1.absBoundingRect(qrect=True)
        after_r2 = item2.absBoundingRect(qrect=True)
        after_r3 = item3.absBoundingRect(qrect=True)
        assert after_r1.width() > before_r1.width()
        assert not _rects_overlap(
            [int(after_r2.x()), int(after_r2.y()), int(after_r2.width()), int(after_r2.height())],
            [int(after_r3.x()), int(after_r3.y()), int(after_r3.width()), int(after_r3.height())],
            min_gap=8,
        )

        cmd.redo()  # initial_redo no-op
        cmd.undo()
        assert item1.absBoundingRect(qrect=True) == before_r1
        assert item2.absBoundingRect(qrect=True) == before_r2
        assert item3.absBoundingRect(qrect=True) == before_r3
        assert item1.fontformat.font_size == before_s1

        cmd.redo()
        assert item1.absBoundingRect(qrect=True) == after_r1
        assert item2.absBoundingRect(qrect=True) == after_r2
        assert item3.absBoundingRect(qrect=True) == after_r3
    finally:
        for obj in (item1, item2, item3, ed1, ed2, ed3):
            obj.deleteLater()


def test_reflow_resolves_crowded_long_text_and_narrow_boxes() -> None:
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from qtpy.QtWidgets import QApplication
    from ballontranslator.ui.text_engine.editing.reflow_align import ReflowAlignCommand
    from ballontranslator.ui.text_engine.editing.widgets import TransTextEdit
    from ballontranslator.ui.text_engine.item import TextBlkItem
    from ballontranslator.utils.fontformat import FontFormat

    app = QApplication.instance() or QApplication([])
    assert app is not None

    specs = [
        ([860, 175, 180, 140], 'H-hey now, how can you be so rough with the Queen... and making it this big!'),
        ([560, 260, 480, 110], 'Heh heh heh, of course! With this, you are going to be broken over and over until you admit it.'),
        ([650, 190, 80, 180], 'Wh-what a horrifying thing to say... something like that...'),
        ([260, 45, 75, 420], 'Heh, are you looking forward to it? Your body is hotter than before, all damp and lukewarm.'),
        ([30, 260, 340, 120], 'Haah, haah... no way... thinking you can do that with such an inexperienced delusion!'),
        ([60, 265, 340, 120], "I'll make you take back those words right away! A greenhorn like you can't break it!"),
    ]
    items: list[TextBlkItem] = []
    editors: list[TransTextEdit] = []
    for idx, (rect, text) in enumerate(specs):
        x, y, w, h = rect
        blk = TextBlock(
            xyxy=[x, y, x + w, y + h],
            _bounding_rect=[x, y, w, h],
            translation=text,
            fontformat=FontFormat(font_size=22.0, vertical=False),
        )
        item = TextBlkItem(blk, idx)
        editor = TransTextEdit(idx, None)
        editor.setPlainText(text)
        items.append(item)
        editors.append(editor)

    try:
        cfg = AutoAlignConfig(
            min_gap=8,
            page_margin=4,
            align_axes=True,
            reflow=True,
            min_readable_font_px=10,
            target_aspect_ratio=0.6,
        )
        cmd = ReflowAlignCommand(items, editors, cfg, page_size=(1080, 760))
        assert not cmd.isObsolete()
        # Narrow boxes (indices 2 and 3) should widen when space allows.
        assert len(cmd.widened) >= 1

        rects = [
            [int(it.absBoundingRect(qrect=True).x()), int(it.absBoundingRect(qrect=True).y()),
             int(it.absBoundingRect(qrect=True).width()), int(it.absBoundingRect(qrect=True).height())]
            for it in items
        ]
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                assert not _rects_overlap(rects[i], rects[j], min_gap=6)
    finally:
        for obj in (*items, *editors):
            obj.deleteLater()


def test_batch_apply_auto_align_with_reflow(tmp_path: Path) -> None:
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from qtpy.QtWidgets import QApplication
    from ballontranslator.utils.fontformat import FontFormat

    app = QApplication.instance() or QApplication([])
    assert app is not None

    Image.new('RGB', (800, 800), color='white').save(tmp_path / 'p1.png')
    narrow = TextBlock(
        xyxy=[100, 100, 140, 240],
        _bounding_rect=[100, 100, 40, 140],
        translation='Narrow box with wrapped words',
        fontformat=FontFormat(font_size=20.0, vertical=False),
    )
    b1 = TextBlock(
        xyxy=[300, 100, 440, 180],
        _bounding_rect=[300, 100, 140, 80],
        translation='First overlapping block',
        fontformat=FontFormat(font_size=20.0, vertical=False),
    )
    b2 = TextBlock(
        xyxy=[300, 130, 440, 210],
        _bounding_rect=[300, 130, 140, 80],
        translation='Second overlapping block',
        fontformat=FontFormat(font_size=20.0, vertical=False),
    )
    proj = SimpleNamespace(
        directory=str(tmp_path),
        current_img=None,
        img_array=None,
        pages={'p1.png': [narrow, b1, b2]},
    )

    changed_pages, changed_blocks = apply_auto_align_to_project(
        proj,
        AutoAlignConfig(min_gap=10, align_axes=False, reflow=True, target_aspect_ratio=0.6),
    )
    assert changed_pages == 1
    assert changed_blocks >= 2
    assert get_block_rect(narrow)[2] > 40
    assert not _rects_overlap(get_block_rect(b1), get_block_rect(b2), min_gap=8)


def test_origin_point_recorded_and_validated() -> None:
    invalid = TextBlock(xyxy=[0, 0, 100, 50], origin_point=['bad', 10])
    assert invalid.origin_point is None

    b1 = TextBlock(xyxy=[100, 100, 200, 150], _bounding_rect=[100, 100, 100, 50])
    b2 = TextBlock(xyxy=[100, 120, 200, 170], _bounding_rect=[100, 120, 100, 50])
    apply_auto_align_to_blocks([b1, b2], AutoAlignConfig(min_gap=10, align_axes=False))
    assert b1.origin_point == [150.0, 125.0]
    assert b2.origin_point == [150.0, 145.0]


def test_origin_pointer_item_toggle_and_canvas_lifecycle() -> None:
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from qtpy.QtWidgets import QApplication
    from ballontranslator.ui.canvas import Canvas
    from ballontranslator.ui.text_engine.item import TextBlkItem
    from ballontranslator.utils.fontformat import FontFormat

    app = QApplication.instance() or QApplication([])
    assert app is not None

    canvas = Canvas()
    blk = TextBlock(
        xyxy=[240, 140, 340, 200],
        _bounding_rect=[240, 140, 100, 60],
        origin_point=[60.0, 60.0],
        translation='Moved textbox',
        fontformat=FontFormat(font_size=18.0, vertical=False),
    )
    item = TextBlkItem(blk, 0)
    try:
        canvas.attach_text_item(item)
        pointer = item._origin_pointer_item
        assert pointer is not None
        assert pointer.parentItem() is canvas.textLayer
        assert not pointer.isVisible()

        canvas.set_origin_pointers_visible(True)
        assert pointer.isVisible()
        assert not pointer.boundingRect().isEmpty()

        canvas.set_origin_pointer_color([220, 40, 60])
        assert pointer._color.red() == 220
        assert pointer._color.green() == 40
        assert pointer._color.blue() == 60

        canvas.set_origin_pointer_width(5.0)
        assert pointer._line_width == pytest.approx(5.0)

        canvas.set_origin_pointers_visible(False)
        assert not pointer.isVisible()

        canvas.removeItem(item)
        assert pointer.parentItem() is item
    finally:
        item.deleteLater()
        canvas.deleteLater()


def test_origin_pointer_shows_for_all_moved_blocks_including_lines_fallback() -> None:
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from qtpy.QtWidgets import QApplication
    from ballontranslator.ui.canvas import Canvas
    from ballontranslator.ui.text_engine.item import TextBlkItem
    from ballontranslator.utils.fontformat import FontFormat

    app = QApplication.instance() or QApplication([])
    assert app is not None

    canvas = Canvas()
    # Two blocks without explicit origin_point (e.g. from an older aligned project),
    # whose original detected `lines` are far from their current `_bounding_rect`.
    items = []
    for idx, (ox, oy, bx, by) in enumerate([(40, 40, 260, 40), (40, 200, 260, 220)]):
        blk = TextBlock(
            xyxy=[bx, by, bx + 100, by + 60],
            _bounding_rect=[bx, by, 100, 60],
            lines=[[[ox, oy], [ox + 60, oy], [ox + 60, oy + 40], [ox, oy + 40]]],
            translation=f'Moved {idx}',
            fontformat=FontFormat(font_size=18.0, vertical=False),
        )
        it = TextBlkItem(blk, idx)
        canvas.attach_text_item(it)
        items.append(it)

    try:
        canvas.set_origin_pointers_visible(True)
        assert all(it._origin_pointer_item.isVisible() for it in items)
    finally:
        for it in items:
            it.deleteLater()
        canvas.deleteLater()


def test_place_outside_all_four_sides_no_overlap_and_sorted() -> None:
    from ballontranslator.utils.textblock_align import compute_restore_inside_deltas

    page_size = (800, 600)
    # 5 blocks near left, right (2 stacked), top, and bottom edges.
    b_left = TextBlock(xyxy=[40, 250, 140, 310], _bounding_rect=[40, 250, 100, 60])
    b_right_top = TextBlock(xyxy=[650, 120, 750, 180], _bounding_rect=[650, 120, 100, 60])
    b_right_bot = TextBlock(xyxy=[650, 140, 750, 200], _bounding_rect=[650, 140, 100, 60])
    b_top = TextBlock(xyxy=[350, 30, 450, 80], _bounding_rect=[350, 30, 100, 50])
    b_bot = TextBlock(xyxy=[350, 520, 450, 570], _bounding_rect=[350, 520, 100, 50])
    blocks = [b_left, b_right_top, b_right_bot, b_top, b_bot]

    cfg = AutoAlignConfig(place_outside=True, outside_top_bottom_only=False, outside_margin=30, min_gap=10)
    changed = apply_auto_align_to_blocks(blocks, cfg, page_size=page_size)
    assert changed == 5

    rects = [get_block_rect(b) for b in blocks]
    # Left box is strictly left of x = -30.
    assert rects[0][0] + rects[0][2] <= -30
    # Right boxes are strictly right of x = 830, and sorted top-to-bottom without crossing.
    assert rects[1][0] >= 830 and rects[2][0] >= 830
    assert rects[1][1] + rects[1][3] + 10 <= rects[2][1]
    # Top box is strictly above y = -30; bottom box is strictly below y = 630.
    assert rects[3][1] + rects[3][3] <= -30
    assert rects[4][1] >= 630

    # Zero pairwise overlaps.
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            assert not _rects_overlap(rects[i], rects[j], min_gap=9)

    # Restore inside returns every block near its recorded origin_point.
    restore_deltas = compute_restore_inside_deltas(blocks, page_size=page_size, page_margin=4)
    assert len(restore_deltas) == 5
    for idx, (dx, dy) in restore_deltas.items():
        r = rects[idx]
        # After restore, the block's CENTER should be near its origin_point.
        # Use the half-width/height of the restored block (original w before widening).
        ox, oy = blocks[idx].origin_point
        # Restore lands cx near ox within page bounds.
        new_cx = r[0] + dx + r[2] * 0.5
        new_cy = r[1] + dy + r[3] * 0.5
        assert abs(new_cy - oy) <= 4.0


def test_place_outside_top_bottom_only_no_left_right() -> None:
    """With outside_top_bottom_only=True every block lands above or below the image."""
    page_size = (800, 600)
    # Blocks near all four edges; without top/bottom-only the left/right ones
    # would go left or right.
    b_left = TextBlock(xyxy=[40, 250, 140, 310], _bounding_rect=[40, 250, 100, 60])
    b_right = TextBlock(xyxy=[650, 300, 750, 360], _bounding_rect=[650, 300, 100, 60])
    b_top = TextBlock(xyxy=[350, 30, 450, 80], _bounding_rect=[350, 30, 100, 50])
    b_bot = TextBlock(xyxy=[350, 520, 450, 570], _bounding_rect=[350, 520, 100, 50])
    blocks = [b_left, b_right, b_top, b_bot]

    cfg = AutoAlignConfig(place_outside=True, outside_top_bottom_only=True, outside_margin=30, min_gap=10)
    changed = apply_auto_align_to_blocks(blocks, cfg, page_size=page_size)
    assert changed == 4

    im_w, im_h = page_size
    for blk in blocks:
        r = get_block_rect(blk)
        x, y, w, h = r
        # Must be strictly above (-margin-h <= y+h <= 0) or below (y >= im_h+margin).
        above = y + h <= 0
        below = y >= im_h
        assert above or below, f"Block still inside image: {r}"
        # Must not be placed left or right of the image.
        assert not (x + w <= 0), f"Block placed on left side: {r}"
        assert not (x >= im_w), f"Block placed on right side: {r}"

    # Zero pairwise overlaps.
    rects = [get_block_rect(b) for b in blocks]
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            assert not _rects_overlap(rects[i], rects[j], min_gap=9)


def test_canvas_scene_rect_expands_for_outside_items() -> None:
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from qtpy.QtCore import QPointF, QRectF
    from qtpy.QtWidgets import QApplication
    from ballontranslator.ui.canvas import Canvas
    from ballontranslator.ui.text_engine.item import TextBlkItem
    from ballontranslator.utils.fontformat import FontFormat

    app = QApplication.instance() or QApplication([])
    assert app is not None

    canvas = Canvas()
    canvas.baseLayer.setRect(QRectF(0, 0, 800, 600))
    canvas.update_scene_rect()
    assert canvas.sceneRect() == QRectF(0, 0, 800, 600)

    blk = TextBlock(
        xyxy=[850, 100, 1050, 180],
        _bounding_rect=[850, 100, 200, 80],
        translation='Outside text',
        fontformat=FontFormat(font_size=18.0, vertical=False),
    )
    item = TextBlkItem(blk, 0)
    try:
        canvas.attach_text_item(item)
        sr = canvas.sceneRect()
        assert sr.left() < 0 and sr.right() > 1050
        assert sr.top() < 0 and sr.bottom() > 600

        # Moving item back inside restores sceneRect to baseLayer bounds.
        item.set_logical_position(QPointF(100, 100))
        canvas.update_scene_rect()
        assert canvas.sceneRect() == QRectF(0, 0, 800, 600)
    finally:
        canvas.removeItem(item)
        item.deleteLater()
        canvas.deleteLater()


def test_auto_align_dialog_outside_controls_roundtrip() -> None:
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from qtpy.QtWidgets import QApplication
    from ballontranslator.ui.auto_align_dialog import AutoAlignDialog

    app = QApplication.instance() or QApplication([])
    assert app is not None

    dlg = AutoAlignDialog()
    try:
        cfg = AutoAlignConfig(place_outside=True, outside_margin=48, outside_box_width=280)
        dlg.load_from_config(cfg)
        assert dlg.place_outside_check.isChecked() is True
        assert dlg.outside_margin_spin.value() == 48
        assert dlg.outside_box_width_spin.value() == 280
        assert dlg.outside_margin_spin.isEnabled() is True
        assert dlg.page_margin_spin.isEnabled() is False

        out = AutoAlignConfig()
        dlg.save_to_config(out)
        assert out.place_outside is True
        assert out.outside_margin == 48
        assert out.outside_box_width == 280

        emitted: list[bool] = []
        dlg.restore_inside_requested.connect(lambda: emitted.append(True))
        dlg.restore_inside_btn.click()
        assert emitted == [True]
    finally:
        dlg.deleteLater()


def test_place_outside_untangles_clustered_and_corner_pointers() -> None:
    from ballontranslator.utils.textblock_align import _segments_intersect

    page_size = (800, 600)
    # Dense cluster near top-right corner and staggered depths on the right side
    # (similar to vertical Japanese columns in a comic panel).
    blocks = [
        TextBlock(xyxy=[680, 70, 740, 260], _bounding_rect=[680, 70, 60, 190]),
        TextBlock(xyxy=[600, 80, 660, 250], _bounding_rect=[600, 80, 60, 170]),
        TextBlock(xyxy=[520, 60, 580, 240], _bounding_rect=[520, 60, 60, 180]),
        TextBlock(xyxy=[440, 100, 500, 320], _bounding_rect=[440, 100, 60, 220]),
        TextBlock(xyxy=[710, 300, 770, 460], _bounding_rect=[710, 300, 60, 160]),
    ]
    cfg = AutoAlignConfig(place_outside=True, outside_margin=32, min_gap=10)
    apply_auto_align_to_blocks(blocks, cfg, page_size=page_size)

    rects = [get_block_rect(b) for b in blocks]
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            assert not _rects_overlap(rects[i], rects[j], min_gap=9)

    # Verify no two (box_center -> origin_point) pointer segments intersect.
    segments = []
    for b, r in zip(blocks, rects):
        box_center = (r[0] + r[2] * 0.5, r[1] + r[3] * 0.5)
        origin = (b.origin_point[0], b.origin_point[1])
        segments.append((box_center, origin))

    for i in range(len(segments)):
        for j in range(i + 1, len(segments)):
            assert not _segments_intersect(
                segments[i][0], segments[i][1], segments[j][0], segments[j][1]
            )


def test_manga_default_fontformat_and_family_resolution() -> None:
    from ballontranslator.utils.fontformat import (
        FontWeight,
        TextAlignment,
        VerticalAlignment,
        manga_default_fontformat,
        resolve_manga_font_family,
    )

    assert resolve_manga_font_family(['Arial', 'Anime Ace 2.0 BB', 'Noto Sans']) == 'Anime Ace 2.0 BB'
    assert resolve_manga_font_family(['Arial', 'Comfortaa']) == 'Comfortaa'

    fmt = manga_default_fontformat(available_families=['Arial', 'CC Wild Words'])
    assert fmt.font_family == 'CC Wild Words'
    assert fmt.alignment == TextAlignment.Center
    assert fmt.vertical_alignment == VerticalAlignment.Center
    assert fmt.font_weight == FontWeight.Medium
    assert fmt.stroke_width > 0
    assert fmt.srgb == [255, 255, 255]
    assert fmt.frgb == [18, 18, 18]
    assert fmt._style_name == 'Manga'


def test_origin_pointer_auto_color_unique_bright_palette() -> None:
    from ballontranslator.ui.text_engine.origin_pointer import origin_pointer_color_for_index

    colors = [origin_pointer_color_for_index(i) for i in range(24)]
    assert len({tuple(c) for c in colors}) == 24
    for rgb in colors:
        assert len(rgb) == 3
        assert all(isinstance(ch, int) and 0 <= ch <= 255 for ch in rgb)
        assert max(rgb) >= 235


def test_origin_pointer_auto_color_canvas_and_dialog_lifecycle() -> None:
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from qtpy.QtWidgets import QApplication
    from ballontranslator.ui.auto_align_dialog import AutoAlignDialog
    from ballontranslator.ui.canvas import Canvas
    from ballontranslator.ui.text_engine.item import TextBlkItem
    from ballontranslator.ui.text_engine.origin_pointer import origin_pointer_color_for_index
    from ballontranslator.utils.config import pcfg
    from ballontranslator.utils.fontformat import FontFormat

    app = QApplication.instance() or QApplication([])
    assert app is not None

    prev_auto = pcfg.auto_align.origin_pointer_auto_color
    canvas = Canvas()
    dialog = AutoAlignDialog()
    items = []
    for idx in range(3):
        blk = TextBlock(
            xyxy=[240, 140 + idx * 80, 340, 200 + idx * 80],
            _bounding_rect=[240, 140 + idx * 80, 100, 60],
            origin_point=[60.0, 60.0 + idx * 80],
            translation=f'Moved {idx}',
            fontformat=FontFormat(font_size=18.0, vertical=False),
        )
        it = TextBlkItem(blk, idx)
        canvas.attach_text_item(it)
        items.append(it)

    try:
        canvas.set_origin_pointers_visible(True)
        canvas.set_origin_pointer_color([30, 147, 229])
        canvas.set_origin_pointer_auto_color(True)

        assigned = [
            (
                it._origin_pointer_item._color.red(),
                it._origin_pointer_item._color.green(),
                it._origin_pointer_item._color.blue(),
            )
            for it in items
        ]
        assert len(set(assigned)) == 3
        for idx, rgb in enumerate(assigned):
            assert list(rgb) == origin_pointer_color_for_index(idx)

        # Manual color changes do not overwrite active auto-color.
        canvas.set_origin_pointer_color([10, 20, 30])
        assert [
            items[0]._origin_pointer_item._color.red(),
            items[0]._origin_pointer_item._color.green(),
            items[0]._origin_pointer_item._color.blue(),
        ] == origin_pointer_color_for_index(0)

        # Reindexing updates the pointer color when refreshed.
        items[0].idx = 5
        canvas.refresh_origin_pointer_color(items[0])
        assert [
            items[0]._origin_pointer_item._color.red(),
            items[0]._origin_pointer_item._color.green(),
            items[0]._origin_pointer_item._color.blue(),
        ] == origin_pointer_color_for_index(5)

        # Disabling auto-color restores the manual color.
        canvas.set_origin_pointer_auto_color(False)
        for it in items:
            c = it._origin_pointer_item._color
            assert [c.red(), c.green(), c.blue()] == [10, 20, 30]

        # Dialog checkbox toggles button enabled state and config.
        dialog.auto_pointer_color_check.setChecked(True)
        assert not dialog.pointer_color_btn.isEnabled()
        assert pcfg.auto_align.origin_pointer_auto_color is True

        dialog.reset_to_defaults()
        assert not dialog.auto_pointer_color_check.isChecked()
        assert dialog.pointer_color_btn.isEnabled()
        assert pcfg.auto_align.origin_pointer_auto_color is False
    finally:
        pcfg.auto_align.origin_pointer_auto_color = prev_auto
        dialog.deleteLater()
        for it in items:
            it.deleteLater()
        canvas.deleteLater()


def test_place_outside_forces_rectangle_horizontal_layout_and_undoes() -> None:
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from qtpy.QtWidgets import QApplication
    from ballontranslator.ui.text_engine.editing.reflow_align import ReflowAlignCommand
    from ballontranslator.ui.text_engine.editing.widgets import TransTextEdit
    from ballontranslator.ui.text_engine.item import TextBlkItem
    from ballontranslator.utils.bubble_shape import BubbleShape
    from ballontranslator.utils.fontformat import FontFormat

    app = QApplication.instance() or QApplication([])
    assert app is not None

    shape = BubbleShape(
        frame=[100, 80, 90, 260],
        nodes=[
            (0.5, 0.0, 0.35, 0.0, 0.65, 0.0),
            (1.0, 0.5, 1.0, 0.35, 1.0, 0.65),
            (0.5, 1.0, 0.65, 1.0, 0.35, 1.0),
            (0.0, 0.5, 0.0, 0.65, 0.0, 0.35),
        ],
    )
    blk = TextBlock(
        xyxy=[100, 80, 190, 340],
        _bounding_rect=[100, 80, 90, 260],
        bubble_shape=shape,
        bubble_layout=True,
        translation=(
            'My mouth is already full of taste and scent, sweet and sour '
            'and messy with each other.'
        ),
        fontformat=FontFormat(font_size=16.0, vertical=True),
    )
    item = TextBlkItem(blk, 0, render_effects=False)
    editor = TransTextEdit(0, None)
    editor.setPlainText(blk.translation)

    cfg = AutoAlignConfig(
        place_outside=True,
        outside_top_bottom_only=True,
        outside_margin=30,
        outside_box_width=320,
        reflow=True,
    )
    try:
        cmd = ReflowAlignCommand([item], [editor], cfg, page_size=(800, 600))
        assert not cmd.isObsolete()
        rect = item.absBoundingRect(qrect=True)
        assert not item.blk.bubble_layout
        assert not item.fontformat.vertical
        assert rect.width() >= 319.0
        assert rect.width() > rect.height()
        assert rect.height() < 260.0
        assert rect.y() + rect.height() <= 0.0

        cmd.undo()
        assert item.blk.bubble_layout is True
        assert item.fontformat.vertical is True
    finally:
        item.geometry_controller.release_render_resources()
        item.deleteLater()
        editor.deleteLater()
