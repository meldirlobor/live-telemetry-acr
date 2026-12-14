from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from live_telemetry_evo.suspension_velocity import (  # noqa: E402
    MAX_DT_S, SuspensionVelocityTracker)
from live_telemetry_evo.telemetry import TelemetryFrame, WHEEL_IDS  # noqa: E402


class SuspensionVelocityTests(unittest.TestCase):
    def _set_travel(self, frame: TelemetryFrame, travel: float) -> None:
        for wid in WHEEL_IDS:
            frame.wheels[wid].susp_t = travel

    def test_compression_is_positive(self) -> None:
        frame = TelemetryFrame()
        tracker = SuspensionVelocityTracker()
        self._set_travel(frame, 0.010)
        tracker.update(frame, 0.0)
        self.assertEqual(frame.wheels["FL"].susp_vel, 0.0)

        self._set_travel(frame, 0.011)
        tracker.update(frame, 0.01)
        for wid in WHEEL_IDS:
            self.assertAlmostEqual(frame.wheels[wid].susp_vel, 0.1)

    def test_rebound_is_negative(self) -> None:
        frame = TelemetryFrame()
        tracker = SuspensionVelocityTracker()
        self._set_travel(frame, 0.020)
        tracker.update(frame, 0.0)
        self._set_travel(frame, 0.015)
        tracker.update(frame, 0.01)
        self.assertAlmostEqual(frame.wheels["FL"].susp_vel, -0.5)

    def test_large_gap_reseeds_instead_of_spiking(self) -> None:
        frame = TelemetryFrame()
        tracker = SuspensionVelocityTracker()
        self._set_travel(frame, 0.010)
        tracker.update(frame, 0.0)
        self._set_travel(frame, 0.020)
        tracker.update(frame, MAX_DT_S + 0.01)
        self.assertEqual(frame.wheels["FL"].susp_vel, 0.0)

        self._set_travel(frame, 0.021)
        tracker.update(frame, MAX_DT_S + 0.02)
        self.assertAlmostEqual(frame.wheels["FL"].susp_vel, 0.1)

    def test_car_epoch_change_resets(self) -> None:
        frame = TelemetryFrame()
        tracker = SuspensionVelocityTracker()
        self._set_travel(frame, 0.010)
        tracker.update(frame, 0.0)
        self._set_travel(frame, 0.011)
        tracker.update(frame, 0.01)

        frame.car_epoch += 1
        tracker.update(frame, 0.02)
        self.assertEqual(frame.wheels["FL"].susp_vel, 0.0)

    def test_stage_epoch_change_resets(self) -> None:
        frame = TelemetryFrame()
        tracker = SuspensionVelocityTracker()
        self._set_travel(frame, 0.010)
        tracker.update(frame, 0.0)
        self._set_travel(frame, 0.011)
        tracker.update(frame, 0.01)

        frame.stage_epoch += 1
        tracker.update(frame, 0.02)
        self.assertEqual(frame.wheels["FL"].susp_vel, 0.0)

    def test_non_finite_travel_is_safe(self) -> None:
        frame = TelemetryFrame()
        tracker = SuspensionVelocityTracker()
        self._set_travel(frame, 0.010)
        tracker.update(frame, 0.0)
        frame.wheels["FL"].susp_t = math.nan
        tracker.update(frame, 0.01)
        self.assertEqual(frame.wheels["FL"].susp_vel, 0.0)

    def test_extreme_velocity_is_clamped(self) -> None:
        frame = TelemetryFrame()
        tracker = SuspensionVelocityTracker()
        self._set_travel(frame, 0.0)
        tracker.update(frame, 0.0)
        self._set_travel(frame, 100.0)
        tracker.update(frame, 0.001)
        self.assertEqual(frame.wheels["FL"].susp_vel, 0.0)


if __name__ == "__main__":
    unittest.main()
