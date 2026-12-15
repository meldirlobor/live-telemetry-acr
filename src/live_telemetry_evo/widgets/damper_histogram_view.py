"""Damper/suspension-velocity histogram panel.

A single draggable widget with a 2x2 grid (FL / FR / RL / RR). Each cell
plots the percentage of samples in each velocity bin, with compression
to the right of zero and rebound to the left. The panel accumulates over
a stage and updates live; it does not need to be visible for the
accumulator to keep collecting.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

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


@dataclass(frozen=True)
class _DisplayBins:
    """Bins actually drawn: the selected ± limit, clamped and aggregated."""

    counts: tuple[int, ...]
    v_min: float
    v_max: float
    bin_width: float
    overflow_low: bool
    overflow_high: bool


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
        # Fixed percentage scale ("2".."10") or "auto".
        self._scale_mode = "5"
        # 0 = Current filled rendering; 1..10 = discrete bars, each
        # aggregating that many 5 mm/s bins (5..50 mm/s wide).
        self._bar_size = 0
        self._horizontal_limit = 300.0
        self._reset_btn = _IconButton("↺", self)
        self._reset_btn.setToolTip("Reset damper histogram")
        self._reset_btn.clicked.connect(self.reset_requested.emit)
        self._reset_btn.raise_()
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    def set_scale_mode(self, mode: str) -> None:
        self._scale_mode = str(mode)
        self.update()

    def set_bar_size(self, size: int) -> None:
        self._bar_size = max(0, min(10, int(size)))
        self.update()

    def set_horizontal_limit(self, limit_mm_s: float) -> None:
        self._horizontal_limit = max(100.0, min(500.0, float(limit_mm_s)))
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

        displays = {wid: self._display_bins(snap.wheels[wid], snap)
                    for wid in WHEEL_IDS}
        y_max = self._global_y_max(snap, displays)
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
            self._draw_cell(p, cells[wid], wid, snap.wheels[wid],
                            displays[wid], y_max)

        p.end()

    # --- chrome --------------------------------------------------------

    def _draw_background(self, p: QPainter) -> None:
        # Opaque by default; per-widget transparency is applied at the
        # widget level with a QGraphicsOpacityEffect, so the whole panel
        # fades without changing the internal paint order.
        p.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
        p.setBrush(QColor(0, 0, 0, 255))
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
        if self._bar_size <= 0:
            return "Current"
        return f"{5 * self._bar_size} mm/s"

    def _draw_footer(self, p: QPainter,
                     snap: DamperHistogramSnapshot) -> None:
        y = GRID_BOTTOM + 2.0
        p.setFont(label_font(15, bold=False))
        p.setPen(_alpha(Colors.white, 0.52))
        p.drawText(QRectF(MARGIN, y, 560.0, 18.0),
                   Qt.AlignLeft | Qt.AlignVCenter,
                   "C = compression · R = rebound · split per corner")
        p.drawText(QRectF(LOGICAL_W - MARGIN - 330.0, y, 330.0, 18.0),
                   Qt.AlignRight | Qt.AlignVCenter,
                   "wheel velocity, not shaft velocity")

    # --- cells ---------------------------------------------------------

    def _display_bins(self, wheel: WheelHistogram,
                      snap: DamperHistogramSnapshot) -> _DisplayBins:
        bw = snap.bin_width_mm_s
        if bw <= 0.0 or not wheel.counts:
            limit = self._horizontal_limit
            return _DisplayBins((), -limit, limit, max(bw, 1.0),
                                False, False)
        full_min = snap.v_min_mm_s
        full_max = snap.v_max_mm_s
        max_limit = min(abs(full_min), abs(full_max))
        limit = max(bw, min(self._horizontal_limit, max_limit))
        start = int(round((-limit - full_min) / bw))
        end = int(round((limit - full_min) / bw))
        start = max(0, min(len(wheel.counts), start))
        end = max(start + 1, min(len(wheel.counts), end))
        inside = list(wheel.counts[start:end])
        below = sum(wheel.counts[:start])
        above = sum(wheel.counts[end:])
        inside[0] += below
        inside[-1] += above
        if self._bar_size <= 0:
            factor = 1
            counts = tuple(inside)
        else:
            factor = self._bar_size
            counts = combine_bins(inside, factor)
        return _DisplayBins(
            counts=counts,
            v_min=-limit,
            v_max=limit,
            bin_width=bw * factor,
            overflow_low=below > 0,
            overflow_high=above > 0,
        )

    def _global_y_max(self, snap: DamperHistogramSnapshot,
                      displays: dict[str, _DisplayBins]) -> float:
        """Shared vertical scale so the four corners can be compared."""
        if self._scale_mode != "auto":
            try:
                return max(0.1, min(100.0, float(self._scale_mode)))
            except ValueError:
                pass
        peak = 0.0
        for wid, wheel in snap.wheels.items():
            display = displays[wid]
            if wheel.total > 0 and display.counts:
                peak = max(peak, max(display.counts) * 100.0 / wheel.total)
        return max(Y_FLOOR_PCT, min(100.0, peak * 1.10))

    def _draw_cell(self, p: QPainter, rect: QRectF, wid: str,
                   wheel: WheelHistogram, display: _DisplayBins,
                   y_max: float) -> None:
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

        self._draw_plot(p, plot, wheel, display, y_max)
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
                   display: _DisplayBins, y_max: float) -> None:
        v_min = display.v_min
        v_max = display.v_max
        split = wheel.split_mm_s
        span = v_max - v_min
        if span <= 0.0 or plot.width() <= 1.0 or plot.height() <= 1.0:
            return

        def x_for(v: float) -> float:
            return plot.left() + (v - v_min) / span * plot.width()

        # Background zones: high-speed compression/rebound stronger than
        # low-speed, clamped to the selected horizontal scale when the
        # per-corner split lies outside the visible range.
        p.setRenderHint(QPainter.Antialiasing, False)
        c_high_start = min(split, v_max)
        c_low_end = min(split, v_max)
        r_low_start = max(-split, v_min)
        r_high_end = max(-split, v_min)
        if c_high_start < v_max:
            p.fillRect(QRectF(x_for(c_high_start), plot.top(),
                              x_for(v_max) - x_for(c_high_start),
                              plot.height()), _alpha(Colors.red, 0.07))
        if c_low_end > 0.0:
            p.fillRect(QRectF(x_for(0.0), plot.top(),
                              x_for(c_low_end) - x_for(0.0),
                              plot.height()), _alpha(Colors.red, 0.035))
        if r_low_start < 0.0:
            p.fillRect(QRectF(x_for(r_low_start), plot.top(),
                              x_for(0.0) - x_for(r_low_start),
                              plot.height()), _alpha(Colors.blue, 0.035))
        if r_high_end > v_min:
            p.fillRect(QRectF(x_for(v_min), plot.top(),
                              x_for(r_high_end) - x_for(v_min),
                              plot.height()), _alpha(Colors.blue, 0.07))

        # Histogram bars. The display counts are already cropped to the
        # selected horizontal scale and aggregated for the selected bar
        # size; 0 = Current contiguous fill, 1..10 = discrete bars.
        counts = display.counts
        if wheel.total > 0 and counts:
            slot = plot.width() / len(counts)
            if self._bar_size <= 0:
                for index, count in enumerate(counts):
                    if count <= 0:
                        continue
                    pct = count * 100.0 / wheel.total
                    height = min(plot.height(), pct / y_max * plot.height())
                    if height < 0.25:
                        continue
                    centre_v = v_min + (index + 0.5) * display.bin_width
                    color = self._bar_color(centre_v, split)
                    p.fillRect(QRectF(plot.left() + index * slot,
                                      plot.bottom() - height,
                                      max(slot, 0.5), height), color)
            else:
                gap = max(0.55, min(1.8, slot * 0.18))
                bar_w = max(0.7, slot - gap)
                for index, count in enumerate(counts):
                    if count <= 0:
                        continue
                    pct = count * 100.0 / wheel.total
                    height = min(plot.height(), pct / y_max * plot.height())
                    if height < 0.25:
                        continue
                    centre_v = v_min + (index + 0.5) * display.bin_width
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
            if v_min < value < v_max:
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

        # Required labels (edges + zero) are always shown; split labels
        # are added only when they are far enough from the other labels
        # not to overlap (important when ±500 is combined with a small
        # per-corner split).
        ticks: list[float] = sorted([v_min, 0.0, v_max])
        min_gap = 58.0
        for candidate in sorted(value for value in (-split, split)
                                if v_min < value < v_max):
            cx = x_for(candidate)
            if all(abs(cx - x_for(tick)) >= min_gap for tick in ticks):
                ticks.append(candidate)
        unique_ticks = sorted(ticks)

        label_y = plot.bottom() + 2.0
        for value in unique_ticks:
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

        # Small overflow markers so out-of-range samples are visible even
        # though the edge bins already contain them.
        p.setFont(label_font(16))
        p.setPen(Colors.yellow)
        if display.overflow_low:
            p.drawText(QRectF(plot.left() + 1.0, plot.top() + 1.0, 14.0, 14.0),
                       Qt.AlignLeft | Qt.AlignTop, "<")
        if display.overflow_high:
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
