"""Combined 2x2 suspension/wheel widget.

Replaces the four independent corner overlay windows with one draggable
window containing all four wheel renderings. The cells are arranged like
a front-view car diagram, matching the layout used by the previous
four-window setup:

    top-left  FR (mirrored inward)   top-right  FL (mirrored inward)
    bottom-left RR                   bottom-right RL

Each child WheelView still owns its own painting and per-wheel state;
the parent only positions them, forwards data, and provides the single
drag/close chrome.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from ..telemetry import WHEEL_IDS, WheelData
from .draggable import DraggableWidget
from .wheel_view import WheelView


# 2 columns x 2 rows of the original 512x316 wheel canvas.
LOGICAL_W = 1024.0
LOGICAL_H = 632.0

# (widget id, column, row). Left column is drawn with the left-side
# mirror so its suspension/inner edge faces the centre; right column
# uses the right-side mirror.
_CELLS: dict[str, tuple[int, int]] = {
    "FR": (0, 0),
    "FL": (1, 0),
    "RR": (0, 1),
    "RL": (1, 1),
}


class SuspensionsView(DraggableWidget):
    """Single overlay containing all four corner wheel widgets."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._wheels: dict[str, WheelView] = {}
        for wid in WHEEL_IDS:
            column, _row = _CELLS[wid]
            child = WheelView(wid, self, visual_left=column == 0,
                              compact_center=True)
            # The parent owns dragging and the single close button.
            child.set_close_visible(False)
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            child.show()
            self._wheels[wid] = child
        if self._close_btn is not None:
            self._close_btn.raise_()
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    def set_data(self, wheels: dict[str, WheelData]) -> None:
        for wid, view in self._wheels.items():
            data = wheels.get(wid)
            if data is not None:
                view.set_data(data)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        cell_w = self.width() / 2.0
        cell_h = self.height() / 2.0
        for wid, view in self._wheels.items():
            column, row = _CELLS[wid]
            view.setGeometry(round(column * cell_w), round(row * cell_h),
                             round(cell_w), round(cell_h))
        if self._close_btn is not None:
            self._close_btn.raise_()
