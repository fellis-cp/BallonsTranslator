"""Dialog for configuring and running batch textbox de-overlap & alignment."""

from __future__ import annotations

from typing import Optional

from qtpy.QtCore import Qt, Signal
from qtpy.QtGui import QColor
from qtpy.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ballontranslator.utils.config import AutoAlignConfig, pcfg
from .framelesswindow import DialogCloseButton, OutsideClickFramelessMixin


class AutoAlignDialog(OutsideClickFramelessMixin, QDialog):
    """Lightweight frameless dialog for auto-aligning and de-overlapping textboxes.

    >>> AutoAlignDialog.__name__
    'AutoAlignDialog'
    """

    apply_current_requested = Signal()
    apply_all_requested = Signal()
    restore_inside_requested = Signal()
    origin_pointers_toggled = Signal(bool)
    origin_pointer_color_changed = Signal(list)
    origin_pointer_auto_color_toggled = Signal(bool)
    origin_pointer_width_changed = Signal(float)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        window_type = getattr(Qt, 'WindowType', Qt)
        super().__init__(
            parent,
            window_type.Dialog | window_type.FramelessWindowHint,
        )
        self.setObjectName('AutoAlignDialog')
        self.setWindowTitle(self.tr('Auto-Align TextBoxes'))
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setMinimumWidth(420)

        widget_attribute = getattr(Qt, 'WidgetAttribute', Qt)
        self.setAttribute(widget_attribute.WA_TranslucentBackground)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(5, 5, 5, 5)

        surface = QFrame(self)
        surface.setObjectName('AutoAlignSurface')
        root_layout.addWidget(surface)

        layout = QVBoxLayout(surface)
        layout.setContentsMargins(20, 16, 20, 18)
        layout.setSpacing(12)

        # Title bar
        self.title_bar = QWidget(surface)
        self.title_bar.setObjectName('AutoAlignTitleBar')
        title_layout = QHBoxLayout(self.title_bar)
        title_layout.setContentsMargins(0, 0, 0, 0)
        self.title_label = QLabel(self.tr('Auto-Align TextBoxes'), self.title_bar)
        self.title_label.setObjectName('AutoAlignTitle')
        title_layout.addWidget(self.title_label)
        title_layout.addStretch()
        self.close_button = DialogCloseButton(self.title_bar)
        self.close_button.clicked.connect(self.reject)
        title_layout.addWidget(self.close_button)
        layout.addWidget(self.title_bar)

        desc = QLabel(
            self.tr(
                'Separate overlapping textboxes/bubbles, optionally widening narrow boxes '
                'and shrinking fonts so text fits comfortably.'
            ),
            surface,
        )
        desc.setObjectName('AutoAlignDescription')
        desc.setWordWrap(True)
        layout.addWidget(desc)

        # -- Spacing & margin section --
        spacing_form = QFormLayout()
        spacing_form.setSpacing(8)
        spacing_form.setContentsMargins(0, 4, 0, 0)

        self.min_gap_spin = QSpinBox(surface)
        self.min_gap_spin.setRange(0, 200)
        self.min_gap_spin.setSuffix(' px')
        self.min_gap_spin.setToolTip(self.tr('Minimum spacing kept between adjacent textboxes.'))
        spacing_form.addRow(self.tr('Minimum gap:'), self.min_gap_spin)

        self.page_margin_spin = QSpinBox(surface)
        self.page_margin_spin.setRange(0, 200)
        self.page_margin_spin.setSuffix(' px')
        self.page_margin_spin.setToolTip(self.tr('Minimum distance kept from page edges.'))
        spacing_form.addRow(self.tr('Page margin:'), self.page_margin_spin)

        self.align_axes_check = QCheckBox(self.tr('Align nearby centers'), surface)
        self.align_axes_check.setToolTip(
            self.tr(
                'Snap nearly-aligned stacked or side-by-side boxes to a shared '
                'center when it does not introduce overlaps.'
            )
        )
        self.align_axes_check.toggled.connect(self._on_align_axes_toggled)
        spacing_form.addRow('', self.align_axes_check)

        self.align_tolerance_spin = QSpinBox(surface)
        self.align_tolerance_spin.setRange(0, 200)
        self.align_tolerance_spin.setSuffix(' px')
        self.align_tolerance_spin.setToolTip(self.tr('Maximum center offset to snap into alignment.'))
        spacing_form.addRow(self.tr('Snap tolerance:'), self.align_tolerance_spin)
        layout.addLayout(spacing_form)

        # Divider
        div = QFrame(surface)
        div.setFrameShape(QFrame.Shape.HLine)
        div.setObjectName('AutoAlignDivider')
        layout.addWidget(div)

        # -- Reflow section --
        reflow_header = QLabel(
            self.tr('<b>Reflow</b>'), surface
        )
        reflow_header.setObjectName('AutoAlignDescription')
        layout.addWidget(reflow_header)

        self.reflow_check = QCheckBox(
            self.tr('Widen narrow boxes and shrink fonts to fit'),
            surface,
        )
        self.reflow_check.setToolTip(
            self.tr(
                'Widen boxes that are too narrow to read comfortably, '
                'then shrink fonts on boxes that still collide after moving.\n'
                'Applies to both Current Page and All Pages (Batch).'
            )
        )
        self.reflow_check.toggled.connect(self._on_reflow_toggled)
        layout.addWidget(self.reflow_check)

        self.apply_autolayout_check = QCheckBox(
            self.tr('Apply auto layout after aligning'),
            surface,
        )
        self.apply_autolayout_check.setToolTip(
            self.tr(
                'Re-flow text into balloon shapes using auto layout after moving textboxes.\n'
                'On the current page this uses the full layout engine (undoable).\n'
                'In batch mode it applies measured flow to bubble/koharu blocks only.'
            )
        )
        layout.addWidget(self.apply_autolayout_check)

        reflow_form = QFormLayout()
        reflow_form.setSpacing(8)
        reflow_form.setContentsMargins(16, 0, 0, 0)

        self.min_font_spin = QSpinBox(surface)
        self.min_font_spin.setRange(6, 72)
        self.min_font_spin.setSuffix(' px')
        self.min_font_spin.setToolTip(self.tr('Font size floor — will not shrink below this.'))
        reflow_form.addRow(self.tr('Min font size:'), self.min_font_spin)

        self.min_box_width_spin = QSpinBox(surface)
        self.min_box_width_spin.setRange(20, 1000)
        self.min_box_width_spin.setSuffix(' px')
        self.min_box_width_spin.setToolTip(self.tr('Narrower boxes than this are candidates for widening.'))
        reflow_form.addRow(self.tr('Min box width:'), self.min_box_width_spin)

        self.target_aspect_spin = QDoubleSpinBox(surface)
        self.target_aspect_spin.setRange(0.1, 5.0)
        self.target_aspect_spin.setSingleStep(0.1)
        self.target_aspect_spin.setDecimals(2)
        self.target_aspect_spin.setToolTip(
            self.tr(
                'Boxes narrower than this width/height ratio will be widened.\n'
                '0.6 = width at least 60 % of height; 1.0 = square.'
            )
        )
        reflow_form.addRow(self.tr('Target w/h ratio:'), self.target_aspect_spin)
        layout.addLayout(reflow_form)

        # -- Outside-image margin section --
        self.place_outside_check = QCheckBox(
            self.tr('Place textboxes outside image'),
            surface,
        )
        self.place_outside_check.setToolTip(
            self.tr(
                'Move textboxes into the outer margin around the image so long '
                'translations are easier to read without covering the artwork.'
            )
        )
        self.place_outside_check.toggled.connect(self._on_place_outside_toggled)
        layout.addWidget(self.place_outside_check)

        outside_form = QFormLayout()
        outside_form.setSpacing(8)
        outside_form.setContentsMargins(16, 0, 0, 0)

        self.outside_top_bottom_check = QCheckBox(
            self.tr('Top / Bottom only (recommended)'),
            surface,
        )
        self.outside_top_bottom_check.setToolTip(
            self.tr(
                'Place all textboxes above or below the image only.\n'
                'Avoids crossed pointer lines and gives wider boxes — '
                'much easier to read than left/right placement.'
            )
        )
        outside_form.addRow('', self.outside_top_bottom_check)

        self.outside_margin_spin = QSpinBox(surface)
        self.outside_margin_spin.setRange(0, 500)
        self.outside_margin_spin.setSuffix(' px')
        self.outside_margin_spin.setToolTip(
            self.tr('Distance kept between the image edge and outside textboxes.')
        )
        outside_form.addRow(self.tr('Outside margin:'), self.outside_margin_spin)

        self.outside_box_width_spin = QSpinBox(surface)
        self.outside_box_width_spin.setRange(60, 1000)
        self.outside_box_width_spin.setSuffix(' px')
        self.outside_box_width_spin.setToolTip(
            self.tr('Minimum width for horizontal textboxes placed outside the image.')
        )
        outside_form.addRow(self.tr('Outside box width:'), self.outside_box_width_spin)
        layout.addLayout(outside_form)

        pointer_row = QHBoxLayout()
        pointer_row.setContentsMargins(0, 0, 0, 0)
        pointer_row.setSpacing(8)
        self.show_pointers_check = QCheckBox(
            self.tr('Show pointer to original location'),
            surface,
        )
        self.show_pointers_check.setToolTip(
            self.tr(
                'Draw a flexible arrow pointer connecting moved textboxes back '
                'to their original bubble/text location.'
            )
        )
        self.show_pointers_check.toggled.connect(self.origin_pointers_toggled.emit)
        pointer_row.addWidget(self.show_pointers_check)
        pointer_row.addStretch()

        self._pointer_color = [30, 147, 229]
        self.pointer_width_spin = QDoubleSpinBox(surface)
        self.pointer_width_spin.setRange(0.5, 12.0)
        self.pointer_width_spin.setSingleStep(0.2)
        self.pointer_width_spin.setDecimals(1)
        self.pointer_width_spin.setSuffix(' px')
        self.pointer_width_spin.setToolTip(self.tr('Origin pointer line thickness'))
        self.pointer_width_spin.valueChanged.connect(self._on_pointer_width_changed)
        pointer_row.addWidget(self.pointer_width_spin)

        self.auto_pointer_color_check = QCheckBox(self.tr('Auto color'), surface)
        self.auto_pointer_color_check.setToolTip(
            self.tr('Assign a unique bright color to each origin pointer line.')
        )
        self.auto_pointer_color_check.toggled.connect(self._on_auto_pointer_color_toggled)
        pointer_row.addWidget(self.auto_pointer_color_check)

        self.pointer_color_btn = QPushButton(surface)
        self.pointer_color_btn.setObjectName('AutoAlignColorButton')
        self.pointer_color_btn.setFixedSize(28, 22)
        self.pointer_color_btn.setToolTip(self.tr('Change origin pointer line color'))
        self.pointer_color_btn.clicked.connect(self._on_pick_pointer_color)
        pointer_row.addWidget(self.pointer_color_btn)
        layout.addLayout(pointer_row)

        # -- Action buttons --
        action_layout = QHBoxLayout()
        action_layout.setContentsMargins(0, 8, 0, 0)
        action_layout.setSpacing(8)

        self.close_btn = QPushButton(self.tr('Close'), surface)
        self.close_btn.setObjectName('AutoAlignSecondaryButton')
        self.close_btn.clicked.connect(self.reject)
        action_layout.addWidget(self.close_btn)

        self.reset_btn = QPushButton(self.tr('Reset Defaults'), surface)
        self.reset_btn.setObjectName('AutoAlignSecondaryButton')
        self.reset_btn.clicked.connect(self.reset_to_defaults)
        action_layout.addWidget(self.reset_btn)

        self.restore_inside_btn = QPushButton(self.tr('Restore Inside'), surface)
        self.restore_inside_btn.setObjectName('AutoAlignSecondaryButton')
        self.restore_inside_btn.setToolTip(
            self.tr('Move textboxes on the current page back to their original locations.')
        )
        self.restore_inside_btn.clicked.connect(self.restore_inside_requested.emit)
        action_layout.addWidget(self.restore_inside_btn)
        action_layout.addStretch()

        self.current_page_btn = QPushButton(self.tr('Current Page'), surface)
        self.current_page_btn.setObjectName('AutoAlignSecondaryButton')
        self.current_page_btn.clicked.connect(self._on_apply_current)
        action_layout.addWidget(self.current_page_btn)

        self.all_pages_btn = QPushButton(self.tr('All Pages (Batch)'), surface)
        self.all_pages_btn.setObjectName('AutoAlignPrimaryButton')
        self.all_pages_btn.clicked.connect(self._on_apply_all)
        action_layout.addWidget(self.all_pages_btn)

        for btn in (
            self.close_btn,
            self.reset_btn,
            self.restore_inside_btn,
            self.current_page_btn,
            self.all_pages_btn,
            self.pointer_color_btn,
        ):
            btn.setAutoDefault(False)

        layout.addLayout(action_layout)
        self.load_from_config(pcfg.auto_align)

    # ------------------------------------------------------------------

    def _on_align_axes_toggled(self, checked: bool) -> None:
        self.align_tolerance_spin.setEnabled(
            bool(checked) and not self.place_outside_check.isChecked()
        )

    def _on_reflow_toggled(self, checked: bool) -> None:
        inside = not self.place_outside_check.isChecked()
        self.min_font_spin.setEnabled(bool(checked) and inside)
        self.min_box_width_spin.setEnabled(bool(checked) and inside)
        self.target_aspect_spin.setEnabled(bool(checked) and inside)
        self.outside_box_width_spin.setEnabled(bool(checked) and not inside)

    def _on_place_outside_toggled(self, checked: bool) -> None:
        outside = bool(checked)
        self.outside_top_bottom_check.setEnabled(outside)
        self.outside_margin_spin.setEnabled(outside)
        self.outside_box_width_spin.setEnabled(outside and self.reflow_check.isChecked())
        self.page_margin_spin.setEnabled(not outside)
        self.align_axes_check.setEnabled(not outside)
        self._on_align_axes_toggled(self.align_axes_check.isChecked())
        self._on_reflow_toggled(self.reflow_check.isChecked())

    def load_from_config(self, config: AutoAlignConfig) -> None:
        self.min_gap_spin.setValue(config.min_gap)
        self.page_margin_spin.setValue(config.page_margin)
        self.align_axes_check.setChecked(config.align_axes)
        self.align_tolerance_spin.setValue(config.align_tolerance)
        self.reflow_check.setChecked(config.reflow)
        self.min_font_spin.setValue(config.min_readable_font_px)
        self.min_box_width_spin.setValue(config.min_box_width)
        self.target_aspect_spin.setValue(config.target_aspect_ratio)
        self.apply_autolayout_check.setChecked(bool(config.apply_autolayout))
        self.place_outside_check.setChecked(bool(config.place_outside))
        self.outside_top_bottom_check.setChecked(bool(config.outside_top_bottom_only))
        self.outside_top_bottom_check.setEnabled(bool(config.place_outside))
        self.outside_margin_spin.setValue(int(config.outside_margin))
        self.outside_box_width_spin.setValue(int(config.outside_box_width))
        self._on_place_outside_toggled(bool(config.place_outside))
        self.show_pointers_check.setChecked(bool(config.show_origin_pointers))
        self.set_pointer_color(config.origin_pointer_color)
        auto_color = bool(config.origin_pointer_auto_color)
        self.auto_pointer_color_check.setChecked(auto_color)
        self.pointer_color_btn.setEnabled(not auto_color)
        self.pointer_width_spin.setValue(float(config.origin_pointer_width))

    def _on_auto_pointer_color_toggled(self, checked: bool) -> None:
        enabled = bool(checked)
        self.pointer_color_btn.setEnabled(not enabled)
        pcfg.auto_align.origin_pointer_auto_color = enabled
        self.origin_pointer_auto_color_toggled.emit(enabled)

    def _on_pointer_width_changed(self, value: float) -> None:
        width = float(value)
        pcfg.auto_align.origin_pointer_width = width
        self.origin_pointer_width_changed.emit(width)

    def set_pointer_color(self, rgb: list[int]) -> None:
        self._pointer_color = [int(rgb[0]), int(rgb[1]), int(rgb[2])]
        r, g, b = self._pointer_color
        self.pointer_color_btn.setStyleSheet(
            f'background-color: rgb({r}, {g}, {b}); '
            'border: 1px solid #888888; border-radius: 4px;'
        )

    def _on_pick_pointer_color(self) -> None:
        initial = QColor(*self._pointer_color)
        color = QColorDialog.getColor(initial, self, self.tr('Select Pointer Color'))
        if not color.isValid():
            return
        rgb = [color.red(), color.green(), color.blue()]
        self.set_pointer_color(rgb)
        pcfg.auto_align.origin_pointer_color = list(rgb)
        self.origin_pointer_color_changed.emit(rgb)

    def save_to_config(self, config: AutoAlignConfig) -> AutoAlignConfig:
        config.min_gap = int(self.min_gap_spin.value())
        config.page_margin = int(self.page_margin_spin.value())
        config.align_axes = bool(self.align_axes_check.isChecked())
        config.align_tolerance = int(self.align_tolerance_spin.value())
        config.reflow = bool(self.reflow_check.isChecked())
        config.apply_autolayout = bool(self.apply_autolayout_check.isChecked())
        config.min_readable_font_px = int(self.min_font_spin.value())
        config.min_box_width = int(self.min_box_width_spin.value())
        config.target_aspect_ratio = float(self.target_aspect_spin.value())
        config.place_outside = bool(self.place_outside_check.isChecked())
        config.outside_top_bottom_only = bool(self.outside_top_bottom_check.isChecked())
        config.outside_margin = int(self.outside_margin_spin.value())
        config.outside_box_width = int(self.outside_box_width_spin.value())
        config.show_origin_pointers = bool(self.show_pointers_check.isChecked())
        config.origin_pointer_color = list(self._pointer_color)
        config.origin_pointer_auto_color = bool(self.auto_pointer_color_check.isChecked())
        config.origin_pointer_width = float(self.pointer_width_spin.value())
        return config

    def current_config(self) -> AutoAlignConfig:
        return self.save_to_config(pcfg.auto_align)

    def reset_to_defaults(self) -> None:
        defaults = AutoAlignConfig()
        self.load_from_config(defaults)
        self.save_to_config(pcfg.auto_align)

    def _on_apply_current(self) -> None:
        self.current_config()
        self.apply_current_requested.emit()

    def _on_apply_all(self) -> None:
        self.current_config()
        self.apply_all_requested.emit()
