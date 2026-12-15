"""Central configuration dashboard overlay.

A draggable panel with paired ``-`` / ``+`` controls for the damper
histogram, general application options, and the combined suspensions
widget. The app supplies getter/stepper/logging callbacks via
:meth:`bind`; this widget only renders and routes clicks.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QWidget

from ..colors import Colors
from ..fonts import label_font
from .draggable import DraggableWidget, _IconButton


# Logical canvas — keep in sync with CONFIG_LOGICAL_W / H in layout.py.
LOGICAL_W = 800.0
LOGICAL_H = 720.0

MARGIN = 16.0
HEADER_H = 70.0
SECTION_H = 36.0
ROW_H = 40.0

LABEL_X = 24.0
LABEL_W = 252.0
MINUS_X = 280.0
VALUE_X = 322.0
VALUE_W = 410.0
PLUS_X = 744.0
CONTROL_SIZE = 32.0

_SECTIONS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("DAMPER HISTOGRAM", (
        ("damper_size", "Size"),
        ("damper_transparency", "Transparency"),
        ("damper_bar_size", "Bar Size"),
        ("damper_horizontal", "Horizontal Scale"),
        ("damper_vertical", "Vertical Scale"),
        ("damper_split_front_compression", "Front Split Compression"),
        ("damper_split_front_extension", "Front Split Extension"),
        ("damper_split_rear_compression", "Rear Split Compression"),
        ("damper_split_rear_extension", "Rear Split Extension"),
    )),
    ("GENERAL", (
        ("polling_hz", "Polling Frequency"),
        ("logging", "Logging"),
    )),
    ("SUSPENSIONS WIDGET", (
        ("suspensions_size", "Size"),
        ("suspensions_transparency", "Transparency"),
    )),
)


def _alpha(color: QColor, alpha: float) -> QColor:
    out = QColor(color)
    out.setAlphaF(max(0.0, min(1.0, alpha)))
    return out


class ConfigurationView(DraggableWidget):
    """Draggable dashboard of settings and a logging toggle."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._values: dict[str, str] = {}
        self._get_values: Callable[[], dict[str, str]] | None = None
        self._on_step: Callable[[str, int], None] | None = None
        self._on_toggle_logging: Callable[[], None] | None = None
        self._is_logging: Callable[[], bool] | None = None

        # Build the fixed row layout once; children are positioned in
        # resizeEvent so the whole panel scales with the overlay.
        self._section_headers: list[tuple[str, float]] = []
        self._rows: list[tuple[str, str, float]] = []
        y = HEADER_H
        for title, rows in _SECTIONS:
            self._section_headers.append((title, y))
            y += SECTION_H
            for key, label in rows:
                self._rows.append((key, label, y))
                y += ROW_H

        self._step_buttons: list[tuple[_IconButton, float, float]] = []
        self._logging_btn: QPushButton | None = None
        self._logging_y = 0.0
        for key, _label, row_y in self._rows:
            if key == "logging":
                btn = QPushButton("Start Logging", self)
                btn.setFocusPolicy(Qt.NoFocus)
                btn.setCursor(Qt.PointingHandCursor)
                btn.setStyleSheet(
                    "QPushButton { background-color: rgba(255,255,255,32);"
                    " color: white; border: 1px solid rgba(255,255,255,90);"
                    " border-radius: 5px; }"
                    " QPushButton:pressed { background-color: rgba(255,255,255,90); }"
                )
                btn.clicked.connect(  # pylint: disable=no-member
                    self._on_logging_clicked)
                btn.show()
                self._logging_btn = btn
                self._logging_y = row_y
                continue
            minus = _IconButton("-", self)
            minus.clicked.connect(
                lambda k=key: self._step(k, -1))
            plus = _IconButton("+", self)
            plus.clicked.connect(
                lambda k=key: self._step(k, 1))
            minus.show()
            plus.show()
            self._step_buttons.append((minus, MINUS_X, row_y))
            self._step_buttons.append((plus, PLUS_X, row_y))
        if self._close_btn is not None:
            self._close_btn.raise_()
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    def bind(
        self,
        *,
        get_values: Callable[[], dict[str, str]],
        on_step: Callable[[str, int], None],
        on_toggle_logging: Callable[[], None],
        is_logging: Callable[[], bool],
    ) -> None:
        self._get_values = get_values
        self._on_step = on_step
        self._on_toggle_logging = on_toggle_logging
        self._is_logging = is_logging
        self.refresh()

    def refresh(self) -> None:
        if self._get_values is not None:
            self._values = dict(self._get_values())
        if self._logging_btn is not None and self._is_logging is not None:
            self._logging_btn.setText(
                "Stop Logging" if self._is_logging() else "Start Logging")
        self.update()

    def _step(self, key: str, delta: int) -> None:
        if self._on_step is not None:
            self._on_step(key, delta)
        self.refresh()

    def _on_logging_clicked(self) -> None:
        if self._on_toggle_logging is not None:
            self._on_toggle_logging()
        self.refresh()

    def showEvent(self, event) -> None:
        self.refresh()
        super().showEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        sx = self.width() / LOGICAL_W
        sy = self.height() / LOGICAL_H
        size = max(18, int(round(CONTROL_SIZE * sy)))
        for button, logical_x, row_y in self._step_buttons:
            button.resize(size, size)
            cy = (row_y + ROW_H / 2.0) * sy
            button.move(round(logical_x * sx),
                        round(cy - size / 2.0))
            button.raise_()
        if self._logging_btn is not None:
            self._logging_btn.setGeometry(
                round(MINUS_X * sx),
                round((self._logging_y + 4.0) * sy),
                round((PLUS_X + CONTROL_SIZE - MINUS_X) * sx),
                round((ROW_H - 8.0) * sy),
            )
            self._logging_btn.setFont(
                label_font(max(10, int(round(20 * sy)))))
            self._logging_btn.raise_()
        if self._close_btn is not None:
            self._close_btn.raise_()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.scale(self.width() / LOGICAL_W, self.height() / LOGICAL_H)

        p.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
        p.setBrush(QColor(18, 22, 28, 245))
        p.drawRoundedRect(QRectF(0.5, 0.5, LOGICAL_W - 1.0, LOGICAL_H - 1.0),
                          10.0, 10.0)

        p.setFont(label_font(34))
        p.setPen(Colors.white)
        p.drawText(QRectF(MARGIN, 4.0, 620.0, 38.0),
                   Qt.AlignLeft | Qt.AlignVCenter, "CONFIGURATION")
        p.setFont(label_font(16, bold=False))
        p.setPen(_alpha(Colors.white, 0.55))
        p.drawText(QRectF(MARGIN, 42.0, 620.0, 20.0),
                   Qt.AlignLeft | Qt.AlignVCenter,
                   "central dashboard · unlock overlay to click controls")

        for title, y in self._section_headers:
            p.setFont(label_font(22))
            p.setPen(_alpha(Colors.blue, 0.95))
            p.drawText(QRectF(MARGIN, y, 620.0, SECTION_H),
                       Qt.AlignLeft | Qt.AlignVCenter, title)

        p.setFont(label_font(20, bold=False))
        for key, label, row_y in self._rows:
            p.setPen(_alpha(Colors.white, 0.86))
            p.drawText(QRectF(LABEL_X, row_y, LABEL_W, ROW_H),
                       Qt.AlignLeft | Qt.AlignVCenter, label)
            if key == "logging":
                continue
            p.setFont(label_font(20))
            p.setPen(Colors.white)
            p.drawText(QRectF(VALUE_X, row_y, VALUE_W, ROW_H),
                       Qt.AlignCenter, self._values.get(key, ""))
            p.setFont(label_font(20, bold=False))
        p.end()
