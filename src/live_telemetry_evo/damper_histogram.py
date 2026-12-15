"""Thread-safe damper/suspension velocity histogram accumulator.

The overlay's polling worker publishes every telemetry frame through
:class:`~live_telemetry_evo.frame_bus.FrameBus`. This module taps that
stream and accumulates a per-wheel histogram of ``WheelData.susp_vel``
at the full polling rate, independently of the UI's display-refresh
paint loop.

The histogram follows the convention used by motorsport data-analysis
tools: positive velocity is compression (bump), negative is rebound,
the x-axis is velocity in mm/s and the y-axis is the percentage of
samples in each bin. The counts are therefore time-weighted as long as
the source publishes at a steady rate.

Kept free of Qt imports so it can be unit-tested headlessly.
"""
from __future__ import annotations

import math
import threading
from collections.abc import Sequence
from dataclasses import dataclass

from .telemetry import TelemetryFrame, WHEEL_IDS


# Accumulator range. The accumulator always stores the widest range the
# UI can display (±500 mm/s, selectable as ±100…±500 in the config
# widget); the widget crops/clamps to the selected horizontal scale so
# changing the scale is display-only and never clears collected data.
V_MIN_MM_S = -500.0
V_MAX_MM_S = 500.0
BIN_WIDTH_MM_S = 5.0
# Low/high-speed damping splits are configured per axle and direction
# (front/rear x compression/extension) in m/s * 1000. The config widget
# exposes 0.050…0.250 m/s in 0.025 m/s steps, default 0.150.
LOW_HIGH_SPLIT_MM_S = 150.0
SPLIT_KEYS: tuple[str, ...] = (
    "front_compression", "front_extension",
    "rear_compression", "rear_extension",
)

# Interval above which a published frame is treated as a pause rather
# than a sample period. Mirrors the velocity tracker's discontinuity
# guard so a menu pause doesn't skew the measured sampling rate.
_MAX_DT_S = 0.25


def combine_bins(counts: Sequence[int], factor: int) -> tuple[int, ...]:
    """Sum adjacent accumulator bins for a wider-bar display mode.

    The accumulator always stores 5 mm/s bins. A 10 mm/s bar mode passes
    ``factor=2``; ``factor=1`` returns the bins unchanged. A final
    partial group is kept rather than dropped, so custom ranges with an
    odd bin count still render every sample.
    """
    if factor <= 1:
        return tuple(counts)
    return tuple(sum(counts[index:index + factor])
                 for index in range(0, len(counts), factor))


@dataclass(frozen=True)
class WheelHistogram:
    """Immutable per-wheel snapshot handed to the widget."""

    counts: tuple[int, ...]
    total: int
    bump_low_pct: float
    bump_high_pct: float
    rebound_low_pct: float
    rebound_high_pct: float
    bump_pct: float
    rebound_pct: float
    max_bump_mm_s: float
    max_rebound_mm_s: float
    current_mm_s: float
    compression_split_mm_s: float
    extension_split_mm_s: float
    overflow_low: int
    overflow_high: int


@dataclass(frozen=True)
class DamperHistogramSnapshot:
    """Everything the widget needs to paint one histogram frame."""

    wheels: dict[str, WheelHistogram]
    v_min_mm_s: float
    v_max_mm_s: float
    bin_width_mm_s: float
    total_samples: int
    elapsed_s: float
    effective_hz: float
    stage_epoch: int
    reset_reason: str
    version: int


class DamperHistogram:
    """Accumulates suspension-velocity samples into fixed linear bins."""

    def __init__(
        self,
        *,
        v_min_mm_s: float = V_MIN_MM_S,
        v_max_mm_s: float = V_MAX_MM_S,
        bin_width_mm_s: float = BIN_WIDTH_MM_S,
        low_high_split_mm_s: float = LOW_HIGH_SPLIT_MM_S,
        motion_ratio: float = 1.0,
        auto_reset_stage: bool = True,
        moving_only: bool = True,
    ) -> None:
        if v_max_mm_s <= v_min_mm_s:
            raise ValueError("v_max_mm_s must be greater than v_min_mm_s")
        if bin_width_mm_s <= 0.0:
            raise ValueError("bin_width_mm_s must be positive")

        self._v_min = float(v_min_mm_s)
        self._v_max = float(v_max_mm_s)
        self._nbins = max(1, int(round((v_max_mm_s - v_min_mm_s)
                                       / bin_width_mm_s)))
        # Recompute from the integer bin count so the edge bins cover the
        # requested window exactly even when the caller passes a width
        # that doesn't divide it evenly.
        self._bin_width = (self._v_max - self._v_min) / self._nbins
        self._splits = {key: float(low_high_split_mm_s)
                        for key in SPLIT_KEYS}
        self._motion_ratio = float(motion_ratio) if motion_ratio > 0 else 1.0
        self._auto_reset_stage = bool(auto_reset_stage)
        # Parked/idle time would otherwise fill the zero bin and make the
        # four damping zones look like a bump bias. Accumulate only while
        # the car is actually moving; a stage is a moving-data analysis.
        self._moving_only = bool(moving_only)

        self._lock = threading.Lock()
        self._counts: dict[str, list[int]] = {}
        self._totals: dict[str, int] = {}
        self._zero: dict[str, int] = {}
        self._max_bump: dict[str, float] = {}
        self._max_rebound: dict[str, float] = {}
        self._current: dict[str, float] = {}
        self._overflow_low: dict[str, int] = {}
        self._overflow_high: dict[str, int] = {}

        self._total_samples = 0
        self._first_t: float | None = None
        self._last_t: float | None = None
        self._sum_dt = 0.0
        self._dt_count = 0
        self._version = 0
        self._reset_reason = "initial"
        self._car_epoch = -1
        self._stage_epoch = -1
        self._reset_locked("initial")

    # --- configuration -------------------------------------------------

    def set_auto_reset_stage(self, enabled: bool) -> None:
        """Whether a new ``stage_epoch`` clears the accumulated data."""
        with self._lock:
            self._auto_reset_stage = bool(enabled)

    @property
    def auto_reset_stage(self) -> bool:
        with self._lock:
            return self._auto_reset_stage

    def set_motion_ratio(self, ratio: float) -> None:
        """Wheel-travel / damper-travel ratio used to convert velocity.

        Default 1.0 means the displayed values are suspension/wheel
        velocity. A correctly configured ratio gives an estimate of
        damper-shaft velocity.
        """
        with self._lock:
            self._motion_ratio = float(ratio) if ratio > 0 else 1.0

    def set_split(self, split_key: str, split_mm_s: float) -> None:
        """Set one front/rear compression/extension split (mm/s).

        ``split_key`` is one of :data:`SPLIT_KEYS`. Existing samples are
        kept; the zone percentages are recomputed from the stored bins on
        the next snapshot, so changing a split is live and does not reset
        the histogram.
        """
        if split_key not in SPLIT_KEYS:
            return
        with self._lock:
            self._splits[split_key] = max(0.0, float(split_mm_s))
            self._version += 1

    def set_splits(self, splits_mm_s: dict[str, float]) -> None:
        with self._lock:
            for key, value in splits_mm_s.items():
                if key in SPLIT_KEYS:
                    self._splits[key] = max(0.0, float(value))
            self._version += 1

    # --- accumulation --------------------------------------------------

    def reset(self, reason: str = "manual") -> None:
        """Clear all accumulated samples but keep the epoch tracking."""
        with self._lock:
            self._reset_locked(reason)

    def update(self, frame: TelemetryFrame, now: float) -> None:
        """Consume one published telemetry frame."""
        with self._lock:
            if frame.car_epoch != self._car_epoch:
                self._reset_locked("car change")
                self._car_epoch = frame.car_epoch
                self._stage_epoch = frame.stage_epoch
            elif frame.stage_epoch != self._stage_epoch:
                if self._auto_reset_stage:
                    self._reset_locked("new stage")
                self._stage_epoch = frame.stage_epoch

            if self._moving_only and frame.engine.speed_kmh < 1.0:
                return

            if self._first_t is None:
                self._first_t = now
                self._last_t = now
            else:
                dt = now - self._last_t if self._last_t is not None else 0.0
                if 0.0 < dt <= _MAX_DT_S:
                    self._sum_dt += dt
                    self._dt_count += 1
                self._last_t = now

            self._total_samples += 1
            for wid in WHEEL_IDS:
                velocity = float(frame.wheels[wid].susp_vel) * 1000.0
                velocity /= self._motion_ratio
                if not math.isfinite(velocity):
                    velocity = 0.0

                index = int(math.floor((velocity - self._v_min)
                                       / self._bin_width))
                if index < 0:
                    index = 0
                    self._overflow_low[wid] += 1
                elif index >= self._nbins:
                    index = self._nbins - 1
                    self._overflow_high[wid] += 1

                self._counts[wid][index] += 1
                self._totals[wid] += 1
                self._current[wid] = velocity
                if velocity == 0.0:
                    self._zero[wid] += 1

                if velocity > 0.0:
                    self._max_bump[wid] = max(self._max_bump[wid], velocity)
                elif velocity < 0.0:
                    self._max_rebound[wid] = max(self._max_rebound[wid],
                                                 -velocity)

            self._version += 1

    def _reset_locked(self, reason: str) -> None:
        self._counts = {wid: [0] * self._nbins for wid in WHEEL_IDS}
        self._totals = {wid: 0 for wid in WHEEL_IDS}
        self._zero = {wid: 0 for wid in WHEEL_IDS}
        self._max_bump = {wid: 0.0 for wid in WHEEL_IDS}
        self._max_rebound = {wid: 0.0 for wid in WHEEL_IDS}
        self._current = {wid: 0.0 for wid in WHEEL_IDS}
        self._overflow_low = {wid: 0 for wid in WHEEL_IDS}
        self._overflow_high = {wid: 0 for wid in WHEEL_IDS}
        self._total_samples = 0
        self._first_t = None
        self._last_t = None
        self._sum_dt = 0.0
        self._dt_count = 0
        self._reset_reason = str(reason)
        self._version += 1

    # --- snapshot ------------------------------------------------------

    def snapshot(self) -> DamperHistogramSnapshot:
        """Return an immutable copy for the UI thread."""
        with self._lock:
            wheels: dict[str, WheelHistogram] = {}
            for wid in WHEEL_IDS:
                total = self._totals[wid]
                axle = "front" if wid in ("FL", "FR") else "rear"
                comp_split = self._splits[f"{axle}_compression"]
                ext_split = self._splits[f"{axle}_extension"]
                counts = self._counts[wid]
                bump_low = bump_high = rebound_low = rebound_high = 0
                for index, count in enumerate(counts):
                    if count <= 0:
                        continue
                    centre = self._v_min + (index + 0.5) * self._bin_width
                    if centre > comp_split:
                        bump_high += count
                    elif centre > 0.0:
                        bump_low += count
                    elif centre < -ext_split:
                        rebound_high += count
                    elif centre < 0.0:
                        rebound_low += count
                # Exact-zero samples still appear in the histogram's zero
                # bin but are excluded from the four-zone summary so the
                # percentages describe damping activity and sum to 100.
                zero_count = self._zero[wid]
                if zero_count:
                    zero_index = int(math.floor(
                        (0.0 - self._v_min) / self._bin_width))
                    zero_index = max(0, min(len(counts) - 1, zero_index))
                    zero_centre = (self._v_min
                                   + (zero_index + 0.5) * self._bin_width)
                    if zero_centre > 0.0:
                        bump_low = max(0, bump_low - zero_count)
                    elif zero_centre < 0.0:
                        rebound_low = max(0, rebound_low - zero_count)
                nonzero = max(0, total - zero_count)

                def pct(value: int, _total: int = nonzero) -> float:
                    return (value * 100.0 / _total) if _total > 0 else 0.0

                wheels[wid] = WheelHistogram(
                    counts=tuple(counts),
                    total=total,
                    bump_low_pct=pct(bump_low),
                    bump_high_pct=pct(bump_high),
                    rebound_low_pct=pct(rebound_low),
                    rebound_high_pct=pct(rebound_high),
                    bump_pct=pct(bump_low + bump_high),
                    rebound_pct=pct(rebound_low + rebound_high),
                    max_bump_mm_s=self._max_bump[wid],
                    max_rebound_mm_s=self._max_rebound[wid],
                    current_mm_s=self._current[wid],
                    compression_split_mm_s=comp_split,
                    extension_split_mm_s=ext_split,
                    overflow_low=self._overflow_low[wid],
                    overflow_high=self._overflow_high[wid],
                )

            elapsed = 0.0
            if self._first_t is not None and self._last_t is not None:
                elapsed = max(0.0, self._last_t - self._first_t)
            effective_hz = (self._dt_count / self._sum_dt
                            if self._sum_dt > 0.0 else 0.0)

            return DamperHistogramSnapshot(
                wheels=wheels,
                v_min_mm_s=self._v_min,
                v_max_mm_s=self._v_max,
                bin_width_mm_s=self._bin_width,
                total_samples=self._total_samples,
                elapsed_s=elapsed,
                effective_hz=effective_hz,
                stage_epoch=self._stage_epoch,
                reset_reason=self._reset_reason,
                version=self._version,
            )
