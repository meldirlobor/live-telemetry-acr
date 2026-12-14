"""Damper/suspension-velocity histogram panel.

A single draggable widget with a 2x2 grid (FL / FR / RL / RR). Each cell
plots the percentage of samples in each velocity bin, with compression
to the right of zero and rebound to the left. The panel accumulates over
a stage and updates live; it does not need to be visible for the
accumulator to keep collecting.
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QPointF, QRectF, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..colors import Colors
from ..damper_histogram import (DamperHistogramSnapshot, WheelHistogram,
                                combine_bins)
from ..fonts import label_font
from ..telemetry import WHEEL_IDS
from .draggable import DraggableWidget, _IconButton


# Logical canvas — keep in sync with ``DAMPER_LOGICAL_W`` / ``_H`` in
# ``layout.py``. The widget scales this whole coordinate system to its
# actual pixel size, exactly like the engine and wheel widgets.
LOGICAL_W = 840.0
LOGICAL_H = 540.0

MARGIN = 14.0
HEADER_TOP = 6.0
HEADER_H = 52.0
GRID_TOP = 62.0
GRID_GAP = 10.0
FOOTER_H = 24.0
GRID_BOTTOM = LOGICAL_H - FOOTER_H

CELL_W = (LOGICAL_W - 2.0 * MARGIN - GRID_GAP) / 2.0
CELL_H = (GRID_BOTTOM - GRID_TOP - GRID_GAP) / 2.0

# Minimum y-axis span. Early in a stage a single bin can contain 100 %
# of the samples; without a floor the chart would rescale wildly for
# the first few seconds.
Y_FLOOR_PCT = 2.0

STAGE_FLASH_S = 2.0


def _alpha(color: QColor, alpha: float) -> QColor:
    out = QColor(color)
    out.setAlphaF(max(0.0, min(1.0, alpha)))
    return out


def _format_duration(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    minutes, secs = divmod(total, 60)
    return f"{minutes}:{secs:02d}"


class DamperHistogramView(DraggableWidget):
    """2x2 live damper-velocity histogram."""

    reset_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._snapshot: DamperHistogramSnapshot | None = None
        self._last_stage_epoch: int | None = None
        self._stage_flash_until = 0.0
        # "auto" or a fixed percentage string ("1", "2", "5", "10", "20").
        self._scale_mode = "auto"
        # "current" (filled area), "5" or "10" (discrete bars in mm/s).
        self._bar_mode = "10"
        # Background alpha, 0..100. The text and bars stay opaque.
        self._background_opacity = 50
        self._reset_btn = _IconButton("↺", self)
        self._reset_btn.setToolTip("Reset damper histogram")
        self._reset_btn.clicked.connect(self.reset_requested.emit)
        self._reset_btn.raise_()
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    def set_scale_mode(self, mode: str) -> None:
        self._scale_mode = str(mode)
        self.update()

    def set_bar_mode(self, mode: str) -> None:
        self._bar_mode = str(mode)
        self.update()

    def set_background_opacity(self, percent: int) -> None:
        self._background_opacity = max(0, min(100, int(percent)))
        self.update()

    def set_reset_visible(self, visible: bool) -> None:
        """Hide the reset button when the HUD is mirrored to VR."""
        self._reset_btn.setVisible(visible)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # The base class sizes/positions the close button; sit the reset
        # button immediately to its left so the two controls line up.
        close = self._close_btn
        if close is not None:
            size = close.width()
            self._reset_btn.resize(size, size)
            self._reset_btn.move(self.width() - 2 * size - 8, 4)
            self._reset_btn.raise_()

    def set_snapshot(self, snapshot: DamperHistogramSnapshot) -> None:
        # The UI repaints at display refresh rate; skip the copy/paint
        # work when the accumulator hasn't advanced.
        if (self._snapshot is not None
                and snapshot.version == self._snapshot.version
                and snapshot.stage_epoch == self._snapshot.stage_epoch):
            return
        if (self._last_stage_epoch is not None
                and snapshot.stage_epoch != self._last_stage_epoch
                and snapshot.reset_reason in ("new stage", "car change")):
            self._stage_flash_until = time.monotonic() + STAGE_FLASH_S
            # The accumulator may skip parked frames right after a stage
            # reset, so schedule one repaint to clear the flash even if
            # no further snapshot arrives.
            QTimer.singleShot(int(STAGE_FLASH_S * 1000.0) + 50, self.update)
        self._last_stage_epoch = snapshot.stage_epoch
        self._snapshot = snapshot
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)

        p.scale(self.width() / LOGICAL_W, self.height() / LOGICAL_H)
        self._draw_background(p)

        snap = self._snapshot
        if snap is None:
            p.setFont(label_font(16))
            p.setPen(_alpha(Colors.white, 0.7))
            p.drawText(QRectF(0.0, 0.0, LOGICAL_W, LOGICAL_H),
                       Qt.AlignCenter, "Waiting for suspension-travel telemetry...")
            p.end()
            return

        self._draw_header(p, snap)
        self._draw_footer(p, snap)

        y_max = self._global_y_max(snap)
        cells = {
            "FL": QRectF(MARGIN, GRID_TOP, CELL_W, CELL_H),
            "FR": QRectF(MARGIN + CELL_W + GRID_GAP, GRID_TOP,
                         CELL_W, CELL_H),
            "RL": QRectF(MARGIN, GRID_TOP + CELL_H + GRID_GAP,
                         CELL_W, CELL_H),
            "RR": QRectF(MARGIN + CELL_W + GRID_GAP,
                         GRID_TOP + CELL_H + GRID_GAP,
                         CELL_W, CELL_H),
        }
        for wid in WHEEL_IDS:
            self._draw_cell(p, cells[wid], wid, snap.wheels[wid], snap, y_max)

        p.end()

    # --- chrome --------------------------------------------------------

    def _draw_background(self, p: QPainter) -> None:
        alpha = int(round(255.0 * self._background_opacity / 100.0))
        p.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
        p.setBrush(QColor(0, 0, 0, alpha))
        p.drawRoundedRect(QRectF(0.5, 0.5, LOGICAL_W - 1.0, LOGICAL_H - 1.0),
                          10.0, 10.0)

    def _draw_header(self, p: QPainter,
                     snap: DamperHistogramSnapshot) -> None:
        p.setFont(label_font(32))
        p.setPen(Colors.white)
        p.drawText(QRectF(MARGIN, 4.0, 520.0, 34.0),
                   Qt.AlignLeft | Qt.AlignVCenter, "DAMPER HISTOGRAM")

        p.setFont(label_font(16, bold=False))
        p.setPen(_alpha(Colors.white, 0.62))
        p.drawText(QRectF(MARGIN, 38.0, 520.0, 16.0),
                   Qt.AlignLeft | Qt.AlignVCenter,
                   "suspension velocity · moving · + = compression")

        # Leave room for the reset + close buttons at the top-right. The
        # buttons are capped at 28 actual pixels, so reserve a generous
        # logical band that still clears them at XS scale.
        right_x = LOGICAL_W - MARGIN - 120.0
        block_w = 300.0
        right = QRectF(right_x - block_w, 5.0, block_w, 26.0)
        p.setFont(label_font(19))
        p.setPen(_alpha(Colors.white, 0.88))
        p.drawText(right, Qt.AlignRight | Qt.AlignVCenter,
                   f"{snap.total_samples:,} samples  ·  "
                   f"{_format_duration(snap.elapsed_s)}")

        second = QRectF(right_x - block_w, 33.0, block_w, 20.0)
        now = time.monotonic()
        if now < self._stage_flash_until:
            p.setFont(label_font(18))
            p.setPen(Colors.green)
            p.drawText(second, Qt.AlignRight | Qt.AlignVCenter,
                       f"RESET  ·  {snap.reset_reason}")
        elif snap.effective_hz <= 0.0:
            p.setFont(label_font(16, bold=False))
            p.setPen(_alpha(Colors.white, 0.55))
            p.drawText(second, Qt.AlignRight | Qt.AlignVCenter,
                       f"waiting  ·  {self._bar_label()}  ·  "
                       f"{self._scale_label()}")
        else:
            low_rate = snap.effective_hz < 200.0
            p.setFont(label_font(18))
            p.setPen(Colors.yellow if low_rate else _alpha(Colors.white, 0.82))
            hz = snap.effective_hz
            if low_rate:
                # Keep the warning short enough for the header block; the
                # bar/scale mode is still visible in the tray.
                text = f"{hz:.0f} Hz — set 250 Hz"
            else:
                text = (f"{hz:.0f} Hz  ·  {self._bar_label()}  ·  "
                        f"{self._scale_label()}")
            p.drawText(second, Qt.AlignRight | Qt.AlignVCenter, text)

    def _scale_label(self) -> str:
        if self._scale_mode == "auto":
            return "auto"
        return f"{self._scale_mode}%"

    def _bar_label(self) -> str:
        if self._bar_mode == "current":
            return "filled"
        return f"{self._bar_mode} mm/s"

    def _draw_footer(self, p: QPainter,
                     snap: DamperHistogramSnapshot) -> None:
        y = GRID_BOTTOM + 2.0
        p.setFont(label_font(15, bold=False))
        p.setPen(_alpha(Colors.white, 0.52))
        p.drawText(QRectF(MARGIN, y, 560.0, 18.0),
                   Qt.AlignLeft | Qt.AlignVCenter,
                   f"C = compression · R = rebound · split ±"
                   f"{snap.low_high_split_mm_s:.0f} mm/s")
        p.drawText(QRectF(LOGICAL_W - MARGIN - 330.0, y, 330.0, 18.0),
                   Qt.AlignRight | Qt.AlignVCenter,
                   "wheel velocity, not shaft velocity")

    # --- cells ---------------------------------------------------------

    def _global_y_max(self, snap: DamperHistogramSnapshot) -> float:
        """Shared vertical scale so the four corners can be compared."""
        if self._scale_mode != "auto":
            try:
                return max(0.1, min(100.0, float(self._scale_mode)))
            except ValueError:
                pass
        peak = 0.0
        for wheel in snap.wheels.values():
            if wheel.total > 0 and wheel.counts:
                peak = max(peak, max(wheel.counts) * 100.0 / wheel.total)
        return max(Y_FLOOR_PCT, min(100.0, peak * 1.10))

    def _draw_cell(self, p: QPainter, rect: QRectF, wid: str,
                   wheel: WheelHistogram,
                   snap: DamperHistogramSnapshot, y_max: float) -> None:
        p.setPen(QPen(QColor(255, 255, 255, 22), 0.8))
        p.setBrush(QColor(255, 255, 255, 9))
        p.drawRoundedRect(rect, 6.0, 6.0)

        title = QRectF(rect.x() + 10.0, rect.y() + 3.0,
                       rect.width() - 20.0, 30.0)
        p.setFont(label_font(26))
        p.setPen(Colors.white)
        p.drawText(title, Qt.AlignLeft | Qt.AlignVCenter, wid)

        p.setFont(label_font(17, bold=False))
        p.setPen(_alpha(Colors.white, 0.76))
        p.drawText(title, Qt.AlignRight | Qt.AlignVCenter,
                   f"B {wheel.bump_pct:.0f}%  ·  R {wheel.rebound_pct:.0f}%")

        inner = QRectF(rect.x() + 10.0, rect.y() + 34.0,
                       rect.width() - 20.0, rect.height() - 64.0)
        plot = QRectF(inner.x() + 40.0, inner.y() + 2.0,
                      inner.width() - 42.0, inner.height() - 20.0)

        self._draw_plot(p, plot, wheel, snap, y_max)
        self._draw_summary(p, rect, wheel)

    @staticmethod
    def _bar_color(centre_v: float, split: float) -> QColor:
        if centre_v > split:
            return _alpha(Colors.red, 0.88)
        if centre_v > 0.0:
            return _alpha(Colors.red, 0.55)
        if centre_v < -split:
            return _alpha(Colors.blue, 0.88)
        if centre_v < 0.0:
            return _alpha(Colors.blue, 0.55)
        return _alpha(Colors.white, 0.55)

    def _draw_plot(self, p: QPainter, plot: QRectF, wheel: WheelHistogram,
                   snap: DamperHistogramSnapshot, y_max: float) -> None:
        v_min = snap.v_min_mm_s
        v_max = snap.v_max_mm_s
        split = snap.low_high_split_mm_s
        span = v_max - v_min
        if span <= 0.0 or plot.width() <= 1.0 or plot.height() <= 1.0:
            return

        def x_for(v: float) -> float:
            return plot.left() + (v - v_min) / span * plot.width()

        # Background zones: high-speed compression/rebound stronger than
        # low-speed, so the four damping regions are visible at a glance.
        p.setRenderHint(QPainter.Antialiasing, False)
        p.fillRect(QRectF(x_for(split), plot.top(),
                          x_for(v_max) - x_for(split), plot.height()),
                   _alpha(Colors.red, 0.07))
        p.fillRect(QRectF(x_for(0.0), plot.top(),
                          x_for(split) - x_for(0.0), plot.height()),
                   _alpha(Colors.red, 0.035))
        p.fillRect(QRectF(x_for(-split), plot.top(),
                          x_for(0.0) - x_for(-split), plot.height()),
                   _alpha(Colors.blue, 0.035))
        p.fillRect(QRectF(x_for(v_min), plot.top(),
                          x_for(-split) - x_for(v_min), plot.height()),
                   _alpha(Colors.blue, 0.07))

        # Histogram bars. Aliased rects meet flush at fractional scales.
        if wheel.total > 0 and wheel.counts:
            if self._bar_mode == "current":
                # Existing filled/contiguous rendering.
                slot = plot.width() / len(wheel.counts)
                for index, count in enumerate(wheel.counts):
                    if count <= 0:
                        continue
                    pct = count * 100.0 / wheel.total
                    height = min(plot.height(), pct / y_max * plot.height())
                    if height < 0.25:
                        continue
                    centre_v = v_min + (index + 0.5) * snap.bin_width_mm_s
                    color = self._bar_color(centre_v, split)
                    p.fillRect(QRectF(plot.left() + index * slot,
                                      plot.bottom() - height,
                                      max(slot, 0.5), height), color)
            else:
                # Discrete bars: aggregate adjacent 5 mm/s bins for the
                # wider modes, then leave a small dark gap between bars.
                factor = 2 if self._bar_mode == "10" else 1
                counts = combine_bins(wheel.counts, factor)
                slot = plot.width() / len(counts)
                gap = max(0.55, min(1.8, slot * 0.18))
                bar_w = max(0.7, slot - gap)
                for index, count in enumerate(counts):
                    if count <= 0:
                        continue
                    pct = count * 100.0 / wheel.total
                    height = min(plot.height(), pct / y_max * plot.height())
                    if height < 0.25:
                        continue
                    centre_v = (v_min + (index + 0.5)
                                * snap.bin_width_mm_s * factor)
                    color = self._bar_color(centre_v, split)
                    p.fillRect(QRectF(plot.left() + index * slot
                                      + (slot - bar_w) / 2.0,
                                      plot.bottom() - height,
                                      bar_w, height), color)

        p.setRenderHint(QPainter.Antialiasing, True)

        # Zero / threshold guides.
        p.setPen(QPen(QColor(255, 255, 255, 55), 0.8))
        p.drawLine(QPointF(x_for(0.0), plot.top()),
                   QPointF(x_for(0.0), plot.bottom()))
        pen = QPen(_alpha(Colors.yellow, 0.65), 0.8, Qt.DashLine)
        p.setPen(pen)
        for value in (-split, split):
            p.drawLine(QPointF(x_for(value), plot.top()),
                       QPointF(x_for(value), plot.bottom()))

        # Baseline.
        p.setPen(QPen(QColor(255, 255, 255, 75), 0.8))
        p.drawLine(plot.bottomLeft(), plot.bottomRight())

        # Live velocity marker.
        if wheel.total > 0:
            current = max(v_min, min(v_max, wheel.current_mm_s))
            x = x_for(current)
            p.setPen(QPen(_alpha(Colors.white, 0.8), 1.0))
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))

        # Axis labels.
        p.setFont(label_font(14, bold=False))
        p.setPen(_alpha(Colors.white, 0.6))
        p.drawText(QRectF(plot.left() - 36.0, plot.top() - 8.0, 34.0, 16.0),
                   Qt.AlignRight | Qt.AlignVCenter, f"{y_max:.0f}%")
        p.drawText(QRectF(plot.left() - 36.0, plot.bottom() - 8.0, 34.0, 16.0),
                   Qt.AlignRight | Qt.AlignVCenter, "0")

        label_y = plot.bottom() + 2.0
        for value in (v_min, -split, 0.0, split, v_max):
            text = "0" if abs(value) < 0.5 else f"{value:+.0f}"
            centre = x_for(value)
            box = QRectF(max(plot.left(), centre - 26.0), label_y,
                         52.0, 16.0)
            if centre <= plot.left() + 1.0:
                align = Qt.AlignLeft
                box.moveLeft(plot.left())
            elif centre >= plot.right() - 1.0:
                align = Qt.AlignRight
                box.moveRight(plot.right())
            else:
                align = Qt.AlignHCenter
            p.drawText(box, align | Qt.AlignVCenter, text)

        if wheel.total <= 0:
            p.setFont(label_font(18, bold=False))
            p.setPen(_alpha(Colors.white, 0.45))
            p.drawText(plot, Qt.AlignCenter, "no samples")

        # Small overflow markers so an out-of-range hit is visible even
        # though the edge bin already contains it.
        p.setFont(label_font(16))
        p.setPen(Colors.yellow)
        if wheel.overflow_low > 0:
            p.drawText(QRectF(plot.left() + 1.0, plot.top() + 1.0, 14.0, 14.0),
                       Qt.AlignLeft | Qt.AlignTop, "<")
        if wheel.overflow_high > 0:
            p.drawText(QRectF(plot.right() - 15.0, plot.top() + 1.0, 14.0, 14.0),
                       Qt.AlignRight | Qt.AlignTop, ">")

    def _draw_summary(self, p: QPainter, rect: QRectF,
                      wheel: WheelHistogram) -> None:
        summary = QRectF(rect.x() + 10.0, rect.bottom() - 28.0,
                         rect.width() - 20.0, 24.0)
        p.setFont(label_font(17, bold=False))
        if wheel.total <= 0:
            p.setPen(_alpha(Colors.white, 0.45))
            p.drawText(summary, Qt.AlignCenter, "collecting...")
            return
        # Left side of the plot is negative velocity (rebound), right side
        # is positive (compression). Keep the summaries on the same sides
        # as the bars they describe.
        p.setPen(_alpha(Colors.blue, 0.96))
        p.drawText(summary, Qt.AlignLeft | Qt.AlignVCenter,
                   f"R lo {wheel.rebound_low_pct:.0f}%  hi {wheel.rebound_high_pct:.0f}%")
        p.setPen(_alpha(Colors.red, 0.92))
        p.drawText(summary, Qt.AlignRight | Qt.AlignVCenter,
                   f"C lo {wheel.bump_low_pct:.0f}%  hi {wheel.bump_high_pct:.0f}%")
