"""Derive per-wheel suspension velocity from successive travel samples.

The games publish suspension *position* (``suspensionTravel``), not
velocity. The damper-histogram widget needs velocity, which is the first
derivative of position::

    susp_vel = (susp_t - susp_t_prev) / dt

Positive velocity means the suspension is compressing (bump); negative
means it is extending (rebound). The value is wheel/suspension velocity,
not damper-shaft velocity — shared memory does not expose the motion
ratio.

Kept free of Qt imports so it can be unit-tested headlessly.
"""
from __future__ import annotations

import math

from .telemetry import TelemetryFrame, WHEEL_IDS


# Gaps longer than this are treated as a discontinuity (game pause,
# reconnect, car teleport). Re-seeding the previous sample avoids
# manufacturing a huge velocity from a long interval.
MAX_DT_S = 0.25

# A physics-level safety cap. Real kerb strikes can reach a few m/s;
# values beyond this are almost certainly a teleport or corrupt frame.
MAX_ABS_VEL_M_S = 20.0


class SuspensionVelocityTracker:
    """Stateful differentiator for the four suspension-travel channels."""

    def __init__(self) -> None:
        self._prev_travel: dict[str, float] = {wid: 0.0 for wid in WHEEL_IDS}
        self._prev_time: float | None = None
        self._car_epoch = -1
        self._stage_epoch = -1

    def reset(self) -> None:
        """Forget the previous sample, keeping the object reusable."""
        self._prev_travel = {wid: 0.0 for wid in WHEEL_IDS}
        self._prev_time = None

    def update(self, frame: TelemetryFrame, now: float) -> None:
        """Write ``susp_vel`` into every wheel of ``frame``.

        The first sample, a car/stage change, and an invalid interval all
        leave the velocities at zero and re-seed the tracker. That is
        deliberate: a zero sample is harmless to the histogram, while a
        spike from a discontinuity would corrupt it.
        """
        if (frame.car_epoch != self._car_epoch
                or frame.stage_epoch != self._stage_epoch):
            self._car_epoch = frame.car_epoch
            self._stage_epoch = frame.stage_epoch
            self.reset()

        if self._prev_time is None:
            self._seed(frame, now)
            return

        dt = now - self._prev_time
        if not math.isfinite(dt) or dt <= 0.0 or dt > MAX_DT_S:
            self._seed(frame, now)
            return

        for wid in WHEEL_IDS:
            wheel = frame.wheels[wid]
            travel = float(wheel.susp_t)
            if not math.isfinite(travel):
                wheel.susp_vel = 0.0
                self._prev_travel[wid] = 0.0
                continue
            velocity = (travel - self._prev_travel[wid]) / dt
            if not math.isfinite(velocity) or abs(velocity) > MAX_ABS_VEL_M_S:
                wheel.susp_vel = 0.0
            else:
                wheel.susp_vel = velocity
            self._prev_travel[wid] = travel

        self._prev_time = now

    def _seed(self, frame: TelemetryFrame, now: float) -> None:
        for wid in WHEEL_IDS:
            wheel = frame.wheels[wid]
            wheel.susp_vel = 0.0
            travel = float(wheel.susp_t)
            self._prev_travel[wid] = travel if math.isfinite(travel) else 0.0
        self._prev_time = now
